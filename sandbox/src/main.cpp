// 第 5 步：clone + namespace + pivot_root + cgroup + seccomp 全量隔离。
#include <fcntl.h>
#include <linux/audit.h>
#include <linux/capability.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <sched.h>
#include <sys/epoll.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/timerfd.h>
#include <sys/types.h>
#include <sys/wait.h>

#include <cerrno>
#include <chrono>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <string>
#include <vector>

#include <fcntl.h>
#include <signal.h>
#include <unistd.h>

static const size_t OUTPUT_LIMIT = 1024 * 1024;  // 单路输出最多收 1MB

static std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 16);
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out += static_cast<char>(c);
                }
        }
    }
    return out;
}

static std::string read_file(const std::string& path) {
    FILE* fp = fopen(path.c_str(), "rb");
    if (!fp) return {};
    std::string data;
    char buf[4096];
    size_t n;
    while ((n = fread(buf, 1, sizeof(buf), fp)) > 0) data.append(buf, n);
    fclose(fp);
    return data;
}

static bool write_file(const std::string& path, const std::string& content) {
    FILE* fp = fopen(path.c_str(), "wb");
    if (!fp) return false;
    fwrite(content.data(), 1, content.size(), fp);
    fclose(fp);
    return true;
}

// cgroupfs 上的文件不支持 fopen("wb") 的截断语义，必须用 open/write
static bool cg_write(const std::string& path, const char* val) {
    int fd = open(path.c_str(), O_WRONLY);
    if (fd < 0) {
        fprintf(stderr, "[warn] open %s: %s\n", path.c_str(), strerror(errno));
        return false;
    }
    ssize_t n = write(fd, val, strlen(val));
    if (n < 0) {
        fprintf(stderr, "[warn] write %s: %s\n", path.c_str(), strerror(errno));
    }
    close(fd);
    return n > 0;
}

// cgroup v2：把子进程放进独立分组并写限额。
// 需要 root 预先把 /sys/fs/cgroup/sandbox chown 给运行用户。
static std::string cg_setup(pid_t child, int mem_mb, int max_pids) {
    char name[80];
    snprintf(name, sizeof(name), "/sys/fs/cgroup/sandbox/sb-%d", (int)child);
    std::string path = name;

    if (mkdir(path.c_str(), 0755) != 0) {
        fprintf(stderr, "[error] cgroup 不可用：%s\n", strerror(errno));
        return "";
    }

    // 三项限额任一写不进去都不算装好；调用方据此拒绝执行（fail-closed）
    char buf[64];
    snprintf(buf, sizeof(buf), "%d", mem_mb * 1024 * 1024);
    bool ok = cg_write(path + "/memory.max", buf);
    snprintf(buf, sizeof(buf), "%d", max_pids);
    ok = cg_write(path + "/pids.max", buf) && ok;
    ok = cg_write(path + "/cpu.max", "50000 100000") && ok;

    snprintf(buf, sizeof(buf), "%d", (int)child);
    // 这一笔决定进程到底有没有进分组：写失败就说明限额不会生效，不能装作装好了
    ok = cg_write(path + "/cgroup.procs", buf) && ok;
    if (!ok) {
        rmdir(path.c_str());
        return "";
    }

    return path;
}

static void cg_destroy(const std::string& path) {
    if (path.empty()) return;
    cg_write(path + "/cgroup.kill", "1");
    // cgroup.kill 只是发信号，进程还没死透时 rmdir 会 EBUSY。重试到进程退干净为止，
    // 否则每强杀一次就在 /sys/fs/cgroup/sandbox 下留一个空目录。
    for (int i = 0; i < 20; i++) {
        if (rmdir(path.c_str()) == 0) return;
        if (errno != EBUSY) break;
        usleep(50 * 1000);
    }
    fprintf(stderr, "[warn] rmdir %s: %s\n", path.c_str(), strerror(errno));
}

// OOM 归因：memory.events 的 oom_kill 计数非 0，说明这个 cgroup 里发生过 OOM 击杀
static bool cg_oom_killed(const std::string& path) {
    if (path.empty()) return false;
    std::string s = read_file(path + "/memory.events");
    size_t p = s.find("oom_kill ");
    if (p == std::string::npos) return false;
    return atol(s.c_str() + p + 9) > 0;
}

// 孙进程在独立 pid ns 里，kill(-pid) 打不到它，统计也只能靠 cgroup
static long cg_cpu_ms(const std::string& path) {
    if (path.empty()) return -1;
    std::string s = read_file(path + "/cpu.stat");
    size_t p = s.find("usage_usec ");
    if (p == std::string::npos) return -1;
    return atol(s.c_str() + p + 11) / 1000;
}

// 5.15 没有 memory.peak，且 memory.current 不含记在别的 cgroup 账上的共享页（实测只有真实
// RSS 的四成）。改读 cgroup.procs 里每个进程的 VmHWM，与 ru_maxrss 同口径。
static long cg_peak_rss_kb(const std::string& path) {
    if (path.empty()) return 0;
    std::string procs = read_file(path + "/cgroup.procs");
    long total = 0;
    size_t pos = 0;
    while (pos < procs.size()) {
        size_t e = procs.find('\n', pos);
        if (e == std::string::npos) e = procs.size();
        std::string pid = procs.substr(pos, e - pos);
        pos = e + 1;
        if (pid.empty()) continue;
        std::string st = read_file("/proc/" + pid + "/status");
        size_t p = st.find("VmHWM:");
        if (p != std::string::npos) total += atol(st.c_str() + p + 6);
    }
    return total;
}

// seccomp-BPF 黑名单：拦截提权、逃逸、内核探针类系统调用。
// 用黑名单而非白名单，因为 Python 启动涉及上百个调用，白名单维护成本过高。
static void install_seccomp() {
    static const int blocked[] = {
        __NR_ptrace, __NR_bpf, __NR_keyctl, __NR_add_key, __NR_request_key,
        __NR_mount, __NR_umount2, __NR_pivot_root, __NR_chroot,
        __NR_reboot, __NR_kexec_load, __NR_init_module, __NR_delete_module,
        __NR_swapon, __NR_swapoff, __NR_setns, __NR_unshare,
        __NR_process_vm_readv, __NR_process_vm_writev,
        __NR_perf_event_open, __NR_userfaultfd,
    };

    std::vector<sock_filter> f;
    f.push_back(BPF_STMT(BPF_LD | BPF_W | BPF_ABS,
                         (unsigned)offsetof(seccomp_data, arch)));
    f.push_back(BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, AUDIT_ARCH_X86_64, 1, 0));
    f.push_back(BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS));

    f.push_back(BPF_STMT(BPF_LD | BPF_W | BPF_ABS,
                         (unsigned)offsetof(seccomp_data, nr)));

    // x32 ABI 的系统调用号带 0x40000000 高位，不拦会绕过下面的黑名单
    f.push_back(BPF_JUMP(BPF_JMP | BPF_JGE | BPF_K, 0x40000000u, 0, 1));
    f.push_back(BPF_STMT(BPF_RET | BPF_K,
                         SECCOMP_RET_ERRNO | (ENOSYS & SECCOMP_RET_DATA)));

    for (int nr : blocked) {
        f.push_back(BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, (unsigned)nr, 0, 1));
        f.push_back(BPF_STMT(BPF_RET | BPF_K,
                             SECCOMP_RET_ERRNO | (EPERM & SECCOMP_RET_DATA)));
    }
    f.push_back(BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW));

    sock_fprog prog;
    prog.len = (unsigned short)f.size();
    prog.filter = f.data();

    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0) {
        perror("PR_SET_NO_NEW_PRIVS");
        _exit(126);
    }
    if (prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &prog) != 0) {
        perror("PR_SET_SECCOMP");
        _exit(126);
    }
}

// 生成驱动脚本：import target，调指定函数，把结果用固定前缀打到 stdout
static std::string build_runner(const std::string& func, const std::string& args) {
    std::string s;
    s += "import json, sys, traceback\n";
    s += "sys.path.insert(0, '.')\n";
    s += "res = {'ok': False}\n";
    s += "try:\n";
    s += "    import target\n";
    s += "    fn = getattr(target, " + std::string("\"") + func + "\")\n";
    s += "    out = fn(*" + args + ")\n";
    s += "    res = {'ok': True, 'output': repr(out)}\n";
    s += "except Exception as e:\n";
    s += "    res = {'ok': False, 'error': type(e).__name__, 'detail': str(e)}\n";
    s += "    traceback.print_exc()\n";
    s += "print('__RESULT__' + json.dumps(res, ensure_ascii=False))\n";
    return s;
}

// 子进程入口：clone 之后从这里开始跑，不返回
struct ChildCtx {
    int out_fd;
    int err_fd;
    int sync_fd;
    const char* workdir;
    const char* rootfs;
    bool no_seccomp;
};

static int child_entry(void* arg) {
    ChildCtx* c = static_cast<ChildCtx*>(arg);

    char ch;
    if (read(c->sync_fd, &ch, 1) != 1) _exit(126);
    close(c->sync_fd);

    // pid namespace 必须在这个 userns 里创建。若和 CLONE_NEWUSER 同一次 clone，
    // 新 pid ns 归属父 userns，mount proc 会因为没有它的 CAP_SYS_ADMIN 而 EPERM。
    if (unshare(CLONE_NEWPID | CLONE_NEWNS | CLONE_NEWNET | CLONE_NEWIPC) != 0) {
        perror("unshare");
        _exit(126);
    }

    // 本进程留在旧 pid ns 里负责回收，真正干活的是新 pid ns 的 1 号进程
    pid_t p = fork();
    if (p < 0) {
        perror("fork");
        _exit(126);
    }
    if (p > 0) {
        int st = 0;
        while (waitpid(p, &st, 0) < 0 && errno == EINTR) {}
        _exit(WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st));
    }

    setsid();

    mount(nullptr, "/", nullptr, MS_REC | MS_PRIVATE, nullptr);

    std::string root = c->rootfs;

    // 运行所需的一切都在 /usr 下；bind 之后 remount 成只读
    mkdir((root + "/usr").c_str(), 0755);
    if (mount("/usr", (root + "/usr").c_str(), nullptr, MS_BIND | MS_REC, nullptr) != 0) {
        perror("bind /usr");
        _exit(126);
    }
    // 只读重挂失败意味着 /usr 可能仍可写，属于必须终止的安全违约
    if (mount(nullptr, (root + "/usr").c_str(), nullptr,
              MS_REMOUNT | MS_BIND | MS_RDONLY, nullptr) != 0) {
        perror("remount /usr ro");
        _exit(126);
    }

    // usrmerge 之后这些顶层目录都是指向 /usr 的符号链接。缺任何一个后面的 exec 都会失败，
    // 与其让 pid 1 带着半个根文件系统跑起来，不如在这里终止。
    auto link_to = [&root](const char* target, const char* name) {
        std::string p = root + "/" + name;
        if (symlink(target, p.c_str()) != 0) {
            fprintf(stderr, "[error] symlink %s: %s\n", p.c_str(), strerror(errno));
            _exit(126);
        }
    };
    link_to("usr/bin", "bin");
    link_to("usr/lib", "lib");
    link_to("usr/lib64", "lib64");
    link_to("usr/sbin", "sbin");

    // 可写的临时目录，限 64M。/tmp 挂不上意味着写入会落到别处（可能不可写也可能无限），必须终止。
    mkdir((root + "/tmp").c_str(), 0777);
    if (mount("tmpfs", (root + "/tmp").c_str(), "tmpfs",
              MS_NOSUID | MS_NODEV, "size=64m") != 0) {
        fprintf(stderr, "[error] tmpfs mount /tmp: %s\n", strerror(errno));
        _exit(126);
    }

    // 把待执行的代码挂进来
    mkdir((root + "/work").c_str(), 0755);
    if (mount(c->workdir, (root + "/work").c_str(), nullptr, MS_BIND | MS_REC, nullptr) != 0) {
        perror("bind work");
        _exit(126);
    }

    // pivot_root 要求 new_root 自己是一个挂载点
    if (mount(root.c_str(), root.c_str(), nullptr, MS_BIND | MS_REC, nullptr) != 0) {
        perror("bind root");
        _exit(126);
    }

    std::string put_old = root + "/.old";
    mkdir(put_old.c_str(), 0755);
    if (syscall(SYS_pivot_root, root.c_str(), put_old.c_str()) != 0) {
        perror("pivot_root");
        _exit(126);
    }

    if (chdir("/") != 0) _exit(126);

    // 必须在 detach 旧根之前挂 proc：实测 detach /.old 成功后，再新建 proc 挂载会 EPERM。
    // 换根之后挂，拿到的才是新 PID namespace 的视图。
    mkdir("/proc", 0555);
    if (mount("proc", "/proc", "proc", MS_NOSUID | MS_NOEXEC | MS_NODEV, nullptr) != 0) {
        fprintf(stderr, "[warn] proc mount: %s\n", strerror(errno));
    }

    umount2("/.old", MNT_DETACH);
    rmdir("/.old");

    // clone 之后 cred 仍是外部 kuid 0，在这个 userns 里没有映射（getuid 返回溢出值 65534）。
    // 容器内 0 映射到外部 nobody，setuid(0) 才真正把权限落到 nobody。
    if (setgid(0) != 0 || setuid(0) != 0) {
        perror("setuid");
        _exit(126);
    }

    dup2(c->out_fd, STDOUT_FILENO);
    dup2(c->err_fd, STDERR_FILENO);
    close(c->out_fd);
    close(c->err_fd);

    // clone 时继承了父进程所有 fd：除 0/1/2 外只有下面两个管道，但它们被 dup2 之后
    // 原值还开着，会跨 exec 传给 Python。全关掉，只留标准三件。
    for (int fd = 3; fd < 1024; fd++) close(fd);

    // 单个文件写入上限 16MB：/work 是宿主目录的 rw bind，不限会把宿主盘写满。
    // 降权之后降低 hard limit 不需要特权；rlimit 跨 exec 继承，Python 及其子进程都受限。
    rlimit fsize{16UL * 1024 * 1024, 16UL * 1024 * 1024};
    if (setrlimit(RLIMIT_FSIZE, &fsize) != 0) {
        perror("setrlimit FSIZE");
        _exit(126);
    }

    // 清空 capability。实测进入沙箱时 CapEff=全 1，此时 mount/pivot_root 只能靠 seccomp
    // 黑名单挡，只有一层。清空后即使漏了某个 syscall 也没权限执行。
    // no_new_privs 已置 1，exec 带 setuid 位的程序也拿不回权限。
    __user_cap_header_struct cap_hdr{};
    cap_hdr.version = _LINUX_CAPABILITY_VERSION_3;
    __user_cap_data_struct cap_data[2] = {};
    if (syscall(SYS_capset, &cap_hdr, cap_data) != 0) {
        perror("capset");
        _exit(126);
    }

    if (!c->no_seccomp) install_seccomp();

    if (chdir("/work") != 0) _exit(126);
    execlp("python3", "python3", "runner.py", (char*)nullptr);
    _exit(127);
}

struct Args {
    std::string code_file;
    std::string func = "main";
    std::string args = "[]";
    int timeout_ms = 3000;
    int memory_mb = 256;
    int max_pids = 64;
    bool no_seccomp = false;
    bool uid_root = false;
};

int main(int argc, char** argv) {
    Args a;
    for (int i = 1; i < argc; i++) {
        std::string k = argv[i];
        auto next = [&]() -> std::string { return (i + 1 < argc) ? argv[++i] : ""; };
        if (k == "--code-file") a.code_file = next();
        else if (k == "--func") a.func = next();
        else if (k == "--args") a.args = next();
        else if (k == "--timeout") a.timeout_ms = atoi(next().c_str());
        else if (k == "--memory-mb") a.memory_mb = atoi(next().c_str());
        else if (k == "--pids") a.max_pids = atoi(next().c_str());
        else if (k == "--no-seccomp") a.no_seccomp = true;
        else if (k == "--uid-root") a.uid_root = true;
        else {
            fprintf(stderr, "未知参数: %s\n", k.c_str());
            return 2;
        }
    }
    if (a.code_file.empty()) {
        fprintf(stderr, "用法: sandbox --code-file x.py [--func f] [--args '[...]'] [--timeout 3000]\n");
        return 2;
    }

    std::string code = read_file(a.code_file);
    if (code.empty()) {
        fprintf(stderr, "读取失败: %s\n", a.code_file.c_str());
        return 2;
    }

    // 工作目录
    char tmpl[] = "/tmp/sb-XXXXXX";
    char* dir = mkdtemp(tmpl);
    if (!dir) { perror("mkdtemp"); return 1; }
    chmod(dir, 0777);  // mkdtemp 默认 0700，沙箱内是 nobody，要能读写
    std::string workdir = dir;
    if (!write_file(workdir + "/target.py", code) ||
        !write_file(workdir + "/runner.py", build_runner(a.func, a.args))) {
        fprintf(stderr, "写入沙箱文件失败\n");
        return 1;
    }

    int out_pipe[2], err_pipe[2];
    if (pipe(out_pipe) || pipe(err_pipe)) { perror("pipe"); return 1; }

    auto t_start = std::chrono::steady_clock::now();

    // 与子进程同步：等 uid_map 写好，它才能开始干活
    int sync_pipe[2];
    if (pipe(sync_pipe)) { perror("pipe"); return 1; }

    // 新根放在工作目录外面，避免 bind 自己造成递归
    std::string rootfs = workdir + "-root";
    if (mkdir(rootfs.c_str(), 0755) != 0) { perror("mkdir rootfs"); return 1; }

    ChildCtx ctx{out_pipe[1], err_pipe[1], sync_pipe[0],
                 workdir.c_str(), rootfs.c_str(), a.no_seccomp};

    // clone 需要自己提供栈，且要传栈顶地址（栈向下增长）
    const size_t STACK_SIZE = 256 * 1024;
    void* stack = mmap(nullptr, STACK_SIZE, PROT_READ | PROT_WRITE,
                       MAP_PRIVATE | MAP_ANONYMOUS | MAP_STACK, -1, 0);
    if (stack == MAP_FAILED) { perror("mmap"); return 1; }

    // 只建 userns，其余 namespace 由 child_entry 在 userns 内 unshare
    int flags = CLONE_NEWUSER | SIGCHLD;
    pid_t pid = clone(child_entry, static_cast<char*>(stack) + STACK_SIZE,
                      flags, &ctx);
    if (pid < 0) {
        perror("clone");
        return 1;
    }

    // 子进程被 sync_pipe 挡着还没动，正好趁这个窗口把它关进 cgroup
    std::string cg = cg_setup(pid, a.memory_mb, a.max_pids);

    // 强制安全步骤失败即拒绝执行：不放行子进程、杀掉它、返回结构化错误。
    // 降级执行等于在没有限额的情况下跑不可信代码，不能以"能跑"换"不安全"。
    auto fail_closed = [&](const std::string& msg) {
        kill(pid, SIGKILL);
        int st = 0;
        while (waitpid(pid, &st, 0) < 0 && errno == EINTR) {}
        printf("{\n");
        printf("  \"exit_code\": 126,\n");
        printf("  \"killed_reason\": null,\n");
        printf("  \"sandbox_error\": \"%s\",\n", json_escape(msg).c_str());
        printf("  \"wall_ms\": 0,\n  \"cpu_ms\": 0,\n  \"peak_mem_kb\": 0,\n");
        printf("  \"stdout\": \"\",\n  \"stderr\": \"\"\n}\n");
        exit(1);
    };

    if (cg.empty()) {
        fail_closed("cgroup 不可用：内存/进程数/CPU 限额无法生效，拒绝执行");
    }

    // user namespace 映射：容器内 uid/gid 0 映射到外部低权账号。
    // 以 root 运行时映射到 nobody，避免沙箱内拿到真 root。
    uid_t outer_uid = getuid();
    gid_t outer_gid = getgid();
    if (outer_uid == 0 && !a.uid_root) {
        outer_uid = 65534;  // nobody
        outer_gid = 65534;
    }

    char path[64], mapbuf[64];
    snprintf(path, sizeof(path), "/proc/%d/setgroups", pid);
    bool map_ok = write_file(path, "deny");
    snprintf(path, sizeof(path), "/proc/%d/uid_map", pid);
    snprintf(mapbuf, sizeof(mapbuf), "0 %d 1\n", (int)outer_uid);
    map_ok = write_file(path, mapbuf) && map_ok;
    snprintf(path, sizeof(path), "/proc/%d/gid_map", pid);
    snprintf(mapbuf, sizeof(mapbuf), "0 %d 1\n", (int)outer_gid);
    map_ok = write_file(path, mapbuf) && map_ok;
    if (!map_ok) {
        fail_closed("user namespace 映射失败：无法完成降权，拒绝执行");
    }

    // 放行子进程
    if (write(sync_pipe[1], "x", 1) != 1) perror("sync");
    close(sync_pipe[1]);
    close(sync_pipe[0]);

    close(out_pipe[1]);
    close(err_pipe[1]);
    fcntl(out_pipe[0], F_SETFL, O_NONBLOCK);
    fcntl(err_pipe[0], F_SETFL, O_NONBLOCK);

    int ep = epoll_create1(0);
    int tfd = timerfd_create(CLOCK_MONOTONIC, TFD_NONBLOCK);

    epoll_event ev{};
    ev.events = EPOLLIN;
    ev.data.fd = out_pipe[0];
    epoll_ctl(ep, EPOLL_CTL_ADD, out_pipe[0], &ev);
    ev.data.fd = err_pipe[0];
    epoll_ctl(ep, EPOLL_CTL_ADD, err_pipe[0], &ev);
    ev.events = EPOLLIN;
    ev.data.fd = tfd;
    epoll_ctl(ep, EPOLL_CTL_ADD, tfd, &ev);

    itimerspec its{};
    its.it_value.tv_sec = a.timeout_ms / 1000;
    its.it_value.tv_nsec = (a.timeout_ms % 1000) * 1000000L;
    timerfd_settime(tfd, 0, &its, nullptr);

    std::string out_buf, err_buf;
    bool timed_out = false;
    int open_fds = 2;

    epoll_event events[4];
    long peak_kb = 0;
    auto next_sample = t_start;
    while (open_fds > 0) {
        int n = epoll_wait(ep, events, 4, 1000);
        if (n < 0) { if (errno == EINTR) continue; break; }

        auto now = std::chrono::steady_clock::now();
        if (now >= next_sample) {
            long m = cg_peak_rss_kb(cg);
            if (m > peak_kb) peak_kb = m;
            next_sample = now + std::chrono::milliseconds(200);
        }

        for (int i = 0; i < n; i++) {
            int fd = events[i].data.fd;
            if (fd == tfd) { timed_out = true; open_fds = 0; break; }

            char buf[8192];
            ssize_t r = read(fd, buf, sizeof(buf));
            if (r > 0) {
                std::string& target = (fd == out_pipe[0]) ? out_buf : err_buf;
                if (target.size() < OUTPUT_LIMIT) target.append(buf, r);
            } else if (r == 0) {
                epoll_ctl(ep, EPOLL_CTL_DEL, fd, nullptr);
                close(fd);
                open_fds--;
            } else if (errno != EAGAIN && errno != EWOULDBLOCK) {
                epoll_ctl(ep, EPOLL_CTL_DEL, fd, nullptr);
                close(fd);
                open_fds--;
            }
        }
    }

    if (timed_out) {
        long m = cg_peak_rss_kb(cg);
        if (m > peak_kb) peak_kb = m;
        if (!cg.empty()) cg_write(cg + "/cgroup.kill", "1");
        else kill(pid, SIGKILL);
    }

    int status = 0;
    rusage ru{};
    wait4(pid, &status, 0, &ru);

    if (!timed_out) { close(out_pipe[0]); close(err_pipe[0]); }
    close(tfd);
    close(ep);

    auto elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - t_start).count();

    int exit_code = -1;
    if (WIFEXITED(status)) exit_code = WEXITSTATUS(status);
    else if (WIFSIGNALED(status)) exit_code = 128 + WTERMSIG(status);

    long cpu_ms = cg_cpu_ms(cg);
    if (cpu_ms < 0) {
        cpu_ms = (ru.ru_utime.tv_sec + ru.ru_stime.tv_sec) * 1000L +
                 (ru.ru_utime.tv_usec + ru.ru_stime.tv_usec) / 1000L;
    }

    const char* reason = nullptr;
    if (cg_oom_killed(cg)) reason = "\"oom\"";
    else if (timed_out) reason = "\"timeout\"";

    // fail-closed 之后，能走到这里说明前置安全步骤全部成立，降级字段恒为 null
    std::string sandbox_error;

    std::string err_json =
        sandbox_error.empty() ? "null" : "\"" + json_escape(sandbox_error) + "\"";

    printf("{\n");
    printf("  \"exit_code\": %d,\n", exit_code);
    printf("  \"killed_reason\": %s,\n", reason ? reason : "null");
    printf("  \"sandbox_error\": %s,\n", err_json.c_str());
    printf("  \"wall_ms\": %lld,\n", (long long)elapsed_ms);
    printf("  \"cpu_ms\": %ld,\n", cpu_ms);
    printf("  \"peak_mem_kb\": %ld,\n",
           peak_kb > ru.ru_maxrss ? peak_kb : ru.ru_maxrss);
    printf("  \"stdout\": \"%s\",\n", json_escape(out_buf).c_str());
    printf("  \"stderr\": \"%s\"\n", json_escape(err_buf).c_str());
    printf("}\n");

    // 清理
    cg_destroy(cg);

    std::string cmd = "rm -rf " + workdir + " " + rootfs;
    if (system(cmd.c_str()) != 0) { /* 忽略清理失败 */ }
    return timed_out ? 124 : 0;
}
