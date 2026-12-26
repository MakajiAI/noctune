"""A Windows notification. Only a convenience: whatever goes wrong here must not touch the run."""
from __future__ import annotations

import os
import subprocess
import sys

# The texts come in through the environment and are put in as text nodes, so nothing in them can run.
_SCRIPT = """
$m = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$x = $m::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$t = $x.GetElementsByTagName('text')
$null = $t.Item(0).AppendChild($x.CreateTextNode($env:YONABE_TUNE_TITLE))
$null = $t.Item(1).AppendChild($x.CreateTextNode($env:YONABE_TUNE_BODY))
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'
$m::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def toast_now(title: str, body: str) -> None:
    if sys.platform != "win32":
        return
    try:
        subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
                         env={**os.environ, "YONABE_TUNE_TITLE": title, "YONABE_TUNE_BODY": body},
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, ValueError):
        pass


toast = toast_now  # the name the runner calls; the tests replace it
