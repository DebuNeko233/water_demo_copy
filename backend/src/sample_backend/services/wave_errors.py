"""采集、回放与标定共用的异常。"""


class SessionExpired(ValueError):
    pass


class InvalidFrame(ValueError):
    pass
