"""Use the schema backend bundled with Home Assistant."""

try:
    from homeassistant.helpers.config_validation import probatio as vol
except ImportError:
    import voluptuous as vol

__all__ = ["vol"]
