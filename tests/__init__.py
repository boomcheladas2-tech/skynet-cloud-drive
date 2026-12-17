# 0.21.3: en las pruebas no se respeta el ritmo de envío a Telegram (sería 1 s por documento)
try:
    from skynet import drive as _drive

    _drive.PACE.update(min=0.0, interval=0.0)
except Exception:  # pragma: no cover
    pass
