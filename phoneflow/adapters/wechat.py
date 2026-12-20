"""Open a configured account through the Android launcher or the local chooser."""

from ..runner import Action


class ProfileUnavailable(Exception):
    pass


def registry(phone, settings):
    def open_wechat(ctx, *, account):
        if account != settings.get("profile", "main"):
            raise ProfileUnavailable
        fixed = settings.get("chooser") == "fixed"
        if fixed:
            x, y = settings["chooser_tap"]
        phone.start("-n", settings.get("component", "com.tencent.mm/.ui.LauncherUI"))
        if fixed:
            phone.pause(settings.get("chooser_wait_s", 0.8))
            phone.tap(x, y)
        return {"status": "submitted"}

    return {"wechat.open": Action(open_wechat, device=True, retry_safe=False)}
