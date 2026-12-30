if __name__ == '__main__':
    from src.crash_log import enable_crash_log

    enable_crash_log()

    import ok

    from src.config import config

    ok = ok.OK(config)
    ok.start()
