// 构建：g++ -std=c++17 -Wall -Wextra -o /tmp/sandbox-init-tests tests/init_failures.cpp
#define main sandbox_program_main
#define unshare sandbox_test_unshare
#include "../src/main.cpp"
#undef unshare
#undef main

#include <cassert>

extern "C" int sandbox_test_unshare(int) noexcept {
    errno = EPERM;
    return -1;
}

int main() {
    // /dev/full 在缓冲流关闭时也可能才报告错误。
    assert(!write_file("/dev/full", "test"));

    int fds[2];
    assert(pipe2(fds, O_CLOEXEC) == 0);
    pid_t child = fork();
    assert(child >= 0);
    if (child == 0) {
        close(fds[0]);
        setup_error_fd = fds[1];
        errno = EPERM;
        setup_fail("mount private");
    }
    close(fds[1]);
    char message[256];
    ssize_t size = read(fds[0], message, sizeof(message));
    assert(size > 0);
    std::string error(message, size);
    assert(error.find("mount private") != std::string::npos);
    int status = 0;
    assert(waitpid(child, &status, 0) == child);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == 126);
    close(fds[0]);

    // 实际 child_entry 遇到 unshare 失败时报告步骤并在 fork/exec 前退出。
    int sync[2], errors[2];
    assert(pipe(sync) == 0 && pipe2(errors, O_CLOEXEC) == 0);
    child = fork();
    assert(child >= 0);
    if (child == 0) {
        close(sync[1]);
        close(errors[0]);
        ChildCtx ctx{-1, -1, sync[0], errors[1], "/unused", "/unused", false};
        child_entry(&ctx);
        _exit(1);
    }
    close(sync[0]);
    close(errors[1]);
    assert(write(sync[1], "x", 1) == 1);
    close(sync[1]);
    size = read(errors[0], message, sizeof(message));
    assert(size > 0 && std::string(message, size).find("unshare") != std::string::npos);
    assert(waitpid(child, &status, 0) == child);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == 126);
    close(errors[0]);

    // 初始化失败时，先终止并回收子进程，再移除已创建的目录和 cgroup。
    char temp[] = "/tmp/sandbox-cleanup-test-XXXXXX";
    char* parent = mkdtemp(temp);
    assert(parent);
    std::string work = std::string(parent) + "/work";
    std::string root = std::string(parent) + "/root";
    std::string cgroup = std::string(parent) + "/cg";
    assert(mkdir(work.c_str(), 0700) == 0);
    assert(mkdir(root.c_str(), 0700) == 0);
    assert(mkdir(cgroup.c_str(), 0700) == 0);
    assert(write_file(work + "/target.py", "test"));
    child = fork();
    assert(child >= 0);
    if (child == 0) {
        for (;;) pause();
    }
    assert(cleanup_initialization(child, cgroup, work, root).empty());
    assert(waitpid(child, &status, WNOHANG) == -1 && errno == ECHILD);
    assert(access(work.c_str(), F_OK) == -1 && errno == ENOENT);
    assert(access(root.c_str(), F_OK) == -1 && errno == ENOENT);
    assert(access(cgroup.c_str(), F_OK) == -1 && errno == ENOENT);

    // cgroup 无法清理时保留目录并返回明确错误。
    assert(mkdir(work.c_str(), 0700) == 0);
    assert(mkdir(root.c_str(), 0700) == 0);
    assert(mkdir(cgroup.c_str(), 0700) == 0);
    assert(write_file(cgroup + "/blocker", "x"));
    child = fork();
    assert(child >= 0);
    if (child == 0) for (;;) pause();
    assert(cleanup_initialization(child, cgroup, work, root).find("cgroup 清理失败") != std::string::npos);
    assert(access(work.c_str(), F_OK) == 0 && access(root.c_str(), F_OK) == 0);
    assert(unlink((cgroup + "/blocker").c_str()) == 0);
    assert(rmdir(cgroup.c_str()) == 0);
    assert(cleanup_dirs(work, root));

    // 不属于本次运行的 rootfs 不能因创建失败而被删除。
    assert(mkdir(work.c_str(), 0700) == 0);
    assert(mkdir(root.c_str(), 0700) == 0);
    assert(cleanup_dirs(work, ""));
    assert(access(root.c_str(), F_OK) == 0);
    assert(rmdir(root.c_str()) == 0);
    assert(rmdir(parent) == 0);
    return 0;
}
