"""Run one approved command on local P1 or SSH, including password sudo."""

from __future__ import annotations

from ember.invest_classify import classify, sudo_inner
from ember.invest_run import run_with_sudo, ssh_exec_line
from ember.runner import RunResult, Secret, TargetSpec, run_local, run_ssh


def run_on_target(
    spec: TargetSpec, secret: Secret | None, command: str, timeout_sec: int, sudo_password: str,
) -> RunResult:
    """Run ``command``. A sudo password, when held, goes only to sudo stdin."""
    if spec.os != "windows" and _wants_sudo(command):
        return _sudo(spec, secret, command, timeout_sec, sudo_password)
    if spec.kind == "local":
        return run_local(command, timeout_sec)
    return run_ssh(spec, secret, command, timeout_sec)


def _wants_sudo(command: str) -> bool:
    verdict = classify(command)
    return bool(verdict.via_sudo)


def _sudo(
    spec: TargetSpec, secret: Secret | None, command: str, timeout_sec: int, sudo_password: str,
) -> RunResult:
    inner, err = sudo_inner(command)
    if err:
        return RunResult(None, "", err)
    if sudo_password:
        if spec.kind == "local":
            return run_with_sudo(inner, sudo_password, timeout_sec)
        if secret is None:
            return RunResult(None, "", "no credential set for this target")
        line = ssh_exec_line(inner, True)
        return run_ssh(spec, secret, line, timeout_sec, sudo_password + "\n")
    if spec.kind == "local":
        return run_local(command, timeout_sec)
    return run_ssh(spec, secret, command, timeout_sec)
