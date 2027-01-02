"""Sending text to a device on a serial port of some computer, and reading what comes back.

One short script does a whole talk: it opens the port at one speed after the other, sends each text and prints each
answer. On Windows, and on the Linux side of a Windows computer, it is PowerShell. On Linux it is Python, with nothing
to install. Everything that varies is checked here and packed as base64, so no text can become part of the script.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass

from ember import winside
from ember.runner import RunResult, TargetSpec

Run = Callable[[str, int], RunResult]
TALK_SEC = 75
LIST_SEC = 30
WAIT_MS = 900  # for the first letter of an answer
QUIET_MS = 150  # after this much silence, an answer is over
MAX_TEXTS = 8
MAX_TEXT = 200
MAX_RATES = 8
_PORT = re.compile(r"COM\d{1,3}|/dev/tty(?:USB|ACM)\d{1,3}")
_LINE = re.compile(r"^EMBER-TALK (\d{3,7}) (\d{1,2}) ([A-Za-z0-9+/=]*)\s*$", re.MULTILINE)
_STOP = re.compile(r"^EMBER-STOP (.{1,300})$", re.MULTILINE)

_WIN_LIST = (
    "$ProgressPreference='SilentlyContinue'; Get-CimInstance Win32_PnPEntity -Filter \"Name LIKE '%(COM%'\" | "
    "ForEach-Object { $_.Name + '  ' + $_.DeviceID }")
_LINUX_LIST = ("ls -l /dev/serial/by-id 2>/dev/null; ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null; true")

_WIN_TALK = """$ProgressPreference='SilentlyContinue'
$j=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('@JOB@')) | ConvertFrom-Json
$raw=[Text.Encoding]::GetEncoding(28591); $p=$null; $done=$false
try {
  foreach ($rate in $j.rates) {
    $p=New-Object System.IO.Ports.SerialPort $j.port,$rate,'None',8,'One'
    $p.Encoding=$raw; $p.WriteTimeout=1000; $p.Open()
    for ($i=0; $i -lt $j.texts.Count; $i++) {
      $p.DiscardInBuffer(); $p.Write($raw.GetString([Convert]::FromBase64String($j.texts[$i])))
      $got=''; $end=(Get-Date).AddMilliseconds($j.wait); $last=(Get-Date).AddMilliseconds(4000)
      while ((Get-Date) -lt $end -and (Get-Date) -lt $last) {
        Start-Sleep -Milliseconds 20; $new=$p.ReadExisting()
        if ($new) { $got+=$new; $end=(Get-Date).AddMilliseconds($j.quiet) }
      }
      "EMBER-TALK $rate $i " + [Convert]::ToBase64String($raw.GetBytes($got))
      if ($i -eq $j.who) {
        $ok=($got -replace '[^A-Za-z0-9]','').ToUpper().Contains($j.want)
        if (-not $ok) { break }
        $done=$true
      }
    }
    $p.Close(); if ($done) { break }
  }
} catch { "EMBER-STOP " + ($_.Exception.Message -replace '\\s+',' ') }
finally { if ($p) { $p.Dispose() } }
"""

_LINUX_TALK = """import base64,json,os,re,select,sys,termios,time
j=json.loads(base64.b64decode('@JOB@'))
def talk(fd,rate):
    a=termios.tcgetattr(fd); s=getattr(termios,'B%d'%rate)
    a[0]=a[1]=a[3]=0; a[2]=termios.CS8|termios.CREAD|termios.CLOCAL; a[4]=a[5]=s; a[6][termios.VMIN]=0
    a[6][termios.VTIME]=0
    termios.tcsetattr(fd,termios.TCSANOW,a)
    for i,text in enumerate(j['texts']):
        termios.tcflush(fd,termios.TCIFLUSH); os.write(fd,base64.b64decode(text))
        got=b''; now=time.monotonic(); last=now+4; end=now+j['wait']/1000
        while time.monotonic()<min(end,last):
            if select.select([fd],[],[],0.02)[0]:
                got+=os.read(fd,4096); end=time.monotonic()+j['quiet']/1000
        print('EMBER-TALK',rate,i,base64.b64encode(got).decode())
        if i==j['who'] and j['want'] not in re.sub('[^A-Za-z0-9]','',got.decode('latin-1')).upper():
            return False
    return True
try:
    fd=os.open(j['port'],os.O_RDWR|os.O_NOCTTY|os.O_NONBLOCK)
    for rate in j['rates']:
        if hasattr(termios,'B%d'%rate) and talk(fd,rate):
            break
    os.close(fd)
except (OSError,termios.error) as e:
    print('EMBER-STOP',e)
"""


class TalkError(ValueError):
    """The talk did not happen. The text says why, for the model and the user."""


@dataclass(frozen=True)
class Talk:
    """What to say on a port. who: which of the texts asks the device what it is; want: what its answer must hold."""
    port: str
    rates: list[int]
    texts: list[str]
    who: int
    want: str


@dataclass(frozen=True)
class Answer:
    rate: int
    at: int
    text: str


def plain(text: str) -> str:
    """Only letters and digits, in capitals: "GMC-800" and "gmc 800" are the same model."""
    return re.sub(r"[^A-Za-z0-9]", "", text or "").upper()


def _encoded(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _line(spec: TargetSpec, port: str, windows: str, linux: str) -> str:
    """The command that runs a script on the side of the computer that has the port."""
    if not port.startswith("COM"):
        return linux
    if spec.os == "windows":
        return windows
    return f"{winside.POWERSHELL} -NoProfile -NonInteractive -EncodedCommand {_encoded(windows)}"


def listing(spec: TargetSpec, run: Run) -> str:
    """The serial ports of a computer, on both sides when it has two, as the system itself lists them."""
    if spec.os == "windows":
        done = run(_WIN_LIST, LIST_SEC)
    else:
        there = f"{winside.POWERSHELL} -NoProfile -NonInteractive -EncodedCommand {_encoded(_WIN_LIST)}"
        done = run(f"{_LINUX_LIST}; if test -x {winside.POWERSHELL}; then {there}; fi", LIST_SEC)
    if done.error or done.exit_code is None:
        raise TalkError(f"{spec.name} could not be asked for its ports: {done.error or 'no answer'}")
    return done.output or ""


def _job(talk: Talk) -> str:
    if not _PORT.fullmatch(talk.port):
        raise TalkError(f"'{talk.port[:40]}' is not a serial port. Ports look like COM17 or /dev/ttyUSB0.")
    if not 0 < len(talk.texts) <= MAX_TEXTS or any(len(t) > MAX_TEXT or not t.isascii() for t in talk.texts):
        raise TalkError(f"At most {MAX_TEXTS} plain commands at a time.")
    job = {"port": talk.port, "rates": [int(r) for r in talk.rates[:MAX_RATES]], "who": talk.who,
           "want": plain(talk.want), "wait": WAIT_MS, "quiet": QUIET_MS,
           "texts": [base64.b64encode(t.encode("ascii")).decode("ascii") for t in talk.texts]}
    return base64.b64encode(json.dumps(job).encode("utf-8")).decode("ascii")


def _read(output: str) -> list[Answer]:
    out = []
    for rate, at, packed in _LINE.findall(output):
        try:
            text = base64.b64decode(packed, validate=True).decode("latin-1")
        except (binascii.Error, ValueError) as exc:
            raise TalkError("The answer came back damaged. Try once more.") from exc
        out.append(Answer(int(rate), int(at), text))
    return out


def hold(spec: TargetSpec, run: Run, talk: Talk) -> list[Answer]:
    """Every answer, in order. Stops at the first speed at which the device says it is the wanted model."""
    job = _job(talk)
    python = f"python3 -I -c {shlex.quote(_LINUX_TALK.replace('@JOB@', job))}"
    done = run(_line(spec, talk.port, _WIN_TALK.replace("@JOB@", job), python), TALK_SEC)
    stop = _STOP.search(done.output or "")
    if stop:
        raise TalkError(_why(talk.port, stop.group(1)))
    answers = _read(done.output or "")
    if not answers:
        raise TalkError(f"The talk on {talk.port} did not run: {(done.error or done.output or 'no output')[:300]}")
    return answers


def _why(port: str, said: str) -> str:
    """What a refusal by the system means, in plain words."""
    low = said.lower()
    if "permission denied" in low:
        return f"{port} is there, but this login may not open it. It has to be in the group dialout."
    if "denied" in low or "busy" in low or "in use" in low:
        return f"{port} is in use by another program, such as scanner or radio software. That has to be closed first."
    if "does not exist" in low or "no such" in low:
        return f"{port} is not there any more."
    return f"{port} could not be used: {said.strip()}"


def readable(text: str) -> bool:
    """Whether an answer is words and not the noise of a wrong speed."""
    body = text.strip("\r\n\0 ")
    good = sum(1 for c in body if " " <= c <= "~" or c in "\r\n\t")
    return len(body) >= 3 and good >= 0.9 * len(body)


def shown(text: str) -> str:
    """An answer as it can be printed: line ends as spaces, other bytes as their numbers."""
    body = text.strip("\r\n\0 ")
    return re.sub(r"[^\x20-\x7e]", lambda m: " " if m.group(0) in "\r\n\t" else f"<{ord(m.group(0)):02X}>", body)
