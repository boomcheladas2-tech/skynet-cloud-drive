"""Qt de mentira: cualquier atributo/llamada funciona, para detectar errores de Python (no de Qt)."""

import sys, types


class Meta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return make(name)

    def __or__(cls, o):
        return cls

    __ror__ = __or__


class Dummy(metaclass=Meta):
    def __init__(self, *a, **k):
        pass

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Dummy()

    def __call__(self, *a, **k):
        return Dummy()

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    def __index__(self):
        return 0

    def __int__(self):
        return 0

    def __float__(self):
        return 0.0

    def __bool__(self):
        return True

    def __getitem__(self, k):
        return ""

    def text(self, *a):
        return ""

    def currentIndex(self, *a):
        return 0

    def currentData(self, *a):
        return 0

    def __str__(self):
        return ""

    def __lt__(self, o):
        return False

    __gt__ = __le__ = __ge__ = __lt__

    def count(self, *a):
        return 0

    def __floordiv__(self, o):
        return 0

    def __ceil__(self):
        return 0

    def __add__(self, o):
        return self

    __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = __or__ = __ror__ = __and__ = __add__


def make(name):
    return Meta(name, (Dummy,), {})


def module(name):
    m = types.ModuleType(name)
    m.__getattr__ = lambda n: make(n)
    return m


def install():
    pkg = module("PySide6")
    for sub in ("QtCore", "QtGui", "QtWidgets", "QtSvg"):
        mod = module("PySide6." + sub)
        setattr(pkg, sub, mod)
        sys.modules["PySide6." + sub] = mod
    sys.modules["PySide6"] = pkg
