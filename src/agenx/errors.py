class AgenxError(Exception):
    """Base class for every error this platform raises on purpose.

    Tool wrappers for external services (Gmail, YouTube, job sources) will
    each subclass this, so a failing service is a typed error that degrades
    one feature instead of an anonymous crash.
    """
