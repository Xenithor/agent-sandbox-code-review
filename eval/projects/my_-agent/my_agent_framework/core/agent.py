"""
core/agent.py —— Agent 抽象基类（练习题版）
请根据提示，自己实现完整代码。

目标：定义所有智能体的统一基类。
- 用 ABC 让本类不能直接实例化
- __init__ 记录 name / llm / system_prompt / _history
- run() 用 @abstractmethod 声明为抽象方法（子类必须实现）
- 提供通用的 add_message / clear_history / get_history
"""
from abc import ABC, abstractmethod
from typing import Optional, List
from .message import Message


class Agent(ABC):
    # TODO 1: 写 __init__，接收 (name, llm, system_prompt=None)
    #          并把 self.name / self.llm / self.system_prompt / self._history 赋值
    #          提示: _history 初始化为空列表 []
    def __init__(self,name,llm,system_prompt=None):
        self.name=name
        self.llm=llm
        self.system_prompt=system_prompt
        self._history=[]
      
    # TODO 2: 用 @abstractmethod 装饰一个 run 方法，声明但不实现
    #          参数 (self, input_text, **kwargs) -> str
    @abstractmethod 
    def run(self, input_text, **kwargs) -> str:
        pass
        
    # TODO 3: 实现 add_message(self, message: Message)，追加到 _history
    def add_message(self,message:Message):
        self._history.append(message)

    # TODO 4: 实现 clear_history(self)，清空 _history
    def clear_history(self):
        self._history.clear()

    # TODO 5: 实现 get_history(self) -> List[Message]，返回 _history 的副本（.copy()）
    def get_history(self) -> List[Message]:
        return self._history.copy()

    # TODO 6: 实现 __str__，返回 f"Agent(name={self.name})"
    def __str__(self):
        return f"Agent(name={self.name})"
