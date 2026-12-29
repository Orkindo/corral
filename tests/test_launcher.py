"""The `corral` command, end to end against a fake docker."""
import json
import re
import subprocess
from pathlib import Path

import pytest

from conftest import ROOT, add_program, write_login


def config(project, **data):
    (project / "corral.json").write_text(json.dumps(data))


def run_args(docker):
    (call,) = docker.calls("run")
    return call["args"]


def test_a_new_box_mounts_the_repository_and_is_fenced(corral, docker, project, monkeypatch):
    (project / "sub").mkdir()
    monkeypatch.chdir(project / "sub")
    assert corral.main(["up"]) == 0
    args = run_args(docker)
    assert f"{project}:/workspace" in args
    assert "--network" not in args
    name = args[args.index("--name") + 1]
    assert re.fullmatch(r"corral-my-project-[0-9a-f]{8}", name)
    for target in ("/commandhistory", "/home/node/.claude", "/home/node/.codex",
                   "/home/node/.ssh", "/home/node/.config/gh"):
        assert any(a.startswith(name + "-") and a.endswith(":" + target) for a in args)
    order = [" ".join(c["args"]) for c in docker.calls("exec")]
    fence = next(i for i, c in enumerate(order) if "init-firewall.sh" in c)
    assert fence < next(i for i, c in enumerate(order) if "init-box.sh" in c)


def test_the_box_gets_the_identity_git_uses_in_the_project(corral, docker, project, home):
    def identity():
        corral.main(["up"])
        args = [c["args"] for c in docker.calls("exec") if c["args"][-1].endswith("init-box.sh")][-1]
        return [a for a in args if a.startswith("GIT_AUTHOR_")]

    (home / ".gitconfig").write_text("[user]\n\tname = Me\n\temail = me@work.test\n")
    assert identity() == ["GIT_AUTHOR_NAME=Me", "GIT_AUTHOR_EMAIL=me@work.test"]
    with (home / ".gitconfig").open("a") as f:
        f.write(f'[includeIf "gitdir:{project.parent}/"]\n\tpath = personal\n')
    (home / "personal").write_text("[user]\n\temail = me@home.test\n")
    assert identity() == ["GIT_AUTHOR_NAME=Me", "GIT_AUTHOR_EMAIL=me@home.test"]
    subprocess.run(["git", "config", "user.email", "me@project.test"], check=True)
    assert identity() == ["GIT_AUTHOR_NAME=Me", "GIT_AUTHOR_EMAIL=me@project.test"]


def test_two_checkouts_never_share_a_box(corral):
    assert corral.names_for(Path("/a/app")) != corral.names_for(Path("/b/app"))


def test_a_box_whose_firewall_failed_is_removed(corral, docker, project):
    docker.state(firewall_rc=1)
    with pytest.raises(SystemExit, match="box was removed"):
        corral.main(["up"])
    assert docker.calls()[-1]["args"][:2] == ["rm", "-f"]
    assert not docker.ran("init-box.sh")


def test_a_running_box_without_a_firewall_is_refused(corral, docker, project):
    docker.state(running=True, firewall=False)
    with pytest.raises(SystemExit, match="WITHOUT a firewall"):
        corral.main(["up"])
    assert corral.main(["up", "--no-firewall"]) == 0


def test_no_firewall_is_explicit_and_loud(corral, docker, project, capfd):
    corral.main(["up", "--no-firewall"])
    assert not docker.ran("init-firewall.sh")
    assert "WARNING: no firewall" in capfd.readouterr().out


def test_config_reaches_the_box(corral, docker, project, capfd):
    docker.state(networks=["app", "proxy"])
    config(project, allow=["pypi.org"], networks=["app", "gone", "proxy"], hosts={"app.local": "traefik"})
    corral.main(["up", "--allow", "10.0.0.0/8"])
    args = run_args(docker)
    assert args[args.index("--network") + 1] == "app"
    assert [c["args"][2] for c in docker.calls("network", "connect")] == ["proxy"]
    assert docker.ran("EXTRA_ALLOWED_DOMAINS=pypi.org 10.0.0.0/8 ")
    assert docker.ran("EXTRA_HOSTS=app.local=traefik ")
    assert "network gone does not exist" in capfd.readouterr().out


@pytest.mark.parametrize("data", [
    {"alow": ["x"]}, {"allow": "pypi.org"}, {"allow": ["a b"]}, {"allow": ["https://pypi.org"]},
    {"networks": ["--privileged"]}, {"hosts": {"a.local": "x y=z"}}, {"hosts": ["a"]}, ["allow"]])
def test_a_bad_config_stops_before_docker_run(corral, docker, project, data):
    (project / "corral.json").write_text(json.dumps(data))
    with pytest.raises(SystemExit):
        corral.main(["up"])
    assert not docker.calls("run")


def test_a_second_entry_reuses_the_box(corral, docker, project, capfd):
    docker.state(running=True, box_image="old")
    corral.main([])
    assert not docker.calls("run")
    assert docker.ran("update-claude.sh")
    assert docker.calls("exec", "-it")[-1]["args"][-1] == "zsh"
    assert "older image" in capfd.readouterr().out


def test_image_is_built_only_when_missing(corral, docker, project):
    corral.main(["up"])
    assert not docker.calls("build")
    docker.state(no_image=True)
    corral.main(["up"])
    assert corral.image_tag() in docker.calls("build")[0]["args"]


def test_home_is_never_mounted(corral, docker, home, monkeypatch):
    for path in (home, home.parent, "/"):
        with pytest.raises(SystemExit, match="refusing to mount"):
            corral.main(["up", "--workspace", str(path)])


def test_only_the_public_mkcert_certificate_is_mounted(corral, docker, project, bins, tmp_path):
    ca = tmp_path / "ca"
    ca.mkdir()
    (ca / "rootCA.pem").write_text("public")
    (ca / "rootCA-key.pem").write_text("private")
    add_program(bins, "mkcert", f"echo {ca}\n")
    corral.main(["up"])
    assert [a for a in run_args(docker) if str(ca) in a] == [f"{ca}/rootCA.pem:/host-mkcert/rootCA.pem:ro"]


def test_logins_are_mounted_and_never_printed(corral, docker, project, home, capfd):
    codex = write_login(home / ".codex/auth.json")
    write_login(home / ".claude/.credentials.json")
    corral.main(["up"])
    args = run_args(docker)
    assert f"{codex}:/home/node/.codex/auth.json" in args
    assert f"{home}/.claude:/var/lib/corral-host/claude" in args
    out = capfd.readouterr()
    assert "test-only-secret" not in str(docker.calls()) + out.out + out.err


def test_exec_passes_the_command_through(corral, docker, project):
    with pytest.raises(SystemExit, match="not running"):
        corral.main(["exec", "ls"])
    docker.state(running=True)
    corral.main(["exec", "npm", "test", "--", "--no-cache"])
    assert docker.calls("exec")[-1]["args"][-4:] == ["npm", "test", "--", "--no-cache"]


def test_down_keeps_volumes_unless_asked(corral, docker, project):
    corral.main(["down"])
    assert not docker.calls("volume", "rm")


@pytest.mark.parametrize("target,fenced", [("go", False), ("start", True)])
def test_make_opens_the_given_project(docker, project, target, fenced):
    r = subprocess.run(["make", "-C", str(ROOT), target, f"DIR={project}", "ALLOW=a.test b.test"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"{project}:/workspace" in run_args(docker)
    assert docker.ran("init-firewall.sh") == fenced
    assert docker.ran("EXTRA_ALLOWED_DOMAINS=a.test b.test ") == fenced
    assert docker.calls("exec", "-it")[-1]["args"][-1] == "zsh"
