import json
import sys
import time
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from depscanlib.ospackages import scan_os_packages
from depscanlib.report import build_scan
from repobuilder import build_repo


def scan(tmp_path, text, name="Dockerfile"):
    root = build_repo(tmp_path, {name: text})
    return scan_os_packages(root, [name])


def install(tmp_path, line):
    found = scan(tmp_path, f"FROM debian\nRUN {line}\n")
    return [(p["name"], p["version"], p["ecosystem"]) for p in found["os_packages"]]


def gaps(found):
    assert all(set(g) == {"file", "line"} for g in found["os_package_gaps"])
    return [g["line"] for g in found["os_package_gaps"]]


def test_a_continued_install_with_comments_and_flags(tmp_path):
    found = scan(
        tmp_path,
        "FROM oraclelinux:9\n"
        "RUN dnf -y update && \\\n"
        "    dnf -y install \\\n"
        "    # Development tools\n"
        "\n"
        "    gcc \\\n"
        "    gcc-c++ && \\\n"
        "    dnf clean all\n",
    )
    assert [(p["name"], p["ecosystem"], p["line"]) for p in found["os_packages"]] == [
        ("gcc", "rpm", 6),
        ("gcc-c++", "rpm", 7),
    ]
    assert found["os_packages"][0] == {
        "name": "gcc",
        "version": None,
        "ecosystem": "rpm",
        "stage": "0",
        "lifecycle": "run",
        "file": "Dockerfile",
        "line": 6,
    }
    assert found["os_package_gaps"] == []


@pytest.mark.parametrize(
    "line, expected",
    [
        (
            "apt-get install -y --no-install-recommends curl=8.5.0-2 libssl3:arm64",
            [("curl", "8.5.0-2", "deb"), ("libssl3", None, "deb")],
        ),
        (
            "apk add --no-cache --virtual .build-deps gcc musl-dev~1.2",
            [("gcc", None, "apk"), ("musl-dev", "1.2", "apk")],
        ),
        ("DEBIAN_FRONTEND=noninteractive apt install -y -t stable tzdata", [("tzdata", None, "deb")]),
        ("apt-get -qq -o Dpkg::Use-Pty=0 install -yt stable tzdata", [("tzdata", None, "deb")]),
        ("set -eux; sudo /usr/bin/apt-get install -y 'jq' # for scripts", [("jq", None, "deb")]),
        ('if true; then (apt-get update&&apt-get install -y "jq=${JQ}"); fi', [("jq", None, "deb")]),
        ("--mount=type=cache,target=/var/cache/apt [ -f x ] || apk add jq|cat", [("jq", None, "apk")]),
        ("microdnf install --setopt install_weak_deps=0 tar", [("tar", None, "rpm")]),
        ("yum install -y zip-3.0-35.el9", [("zip-3.0-35.el9", None, "rpm")]),
        ("tdnf install -y jq", [("jq", None, "rpm")]),
        ("apt-get install -y cur\\\nl", [("curl", None, "deb")]),
    ],
)
def test_each_package_manager(tmp_path, line, expected):
    assert install(tmp_path, line) == expected


def test_stages_decide_the_lifecycle(tmp_path):
    found = scan(
        tmp_path,
        "ARG V=1\n"
        "FROM debian AS Base\n"
        "RUN apt-get install -y tar\n"
        "FROM --platform=$BUILDPLATFORM base AS build\n"
        "RUN apt-get install -y gcc\n"
        "FROM BASE\n"
        "RUN apt-get install -y curl\n",
        "api.dockerfile",
    )
    assert [(p["name"], p["stage"], p["lifecycle"]) for p in found["os_packages"]] == [
        ("tar", "Base", "run"),
        ("gcc", "build", "build"),
        ("curl", "2", "run"),
    ]


@pytest.mark.parametrize(
    "args, base",
    [
        ("ARG BASE=base\n", "${BASE}"),
        ('ARG A=x BASE="base"\n', "$BASE"),
        ("ARG OTHER\n", "${BASE:-base}"),
    ],
)
def test_a_stage_named_through_a_global_arg_ships(tmp_path, args, base):
    found = scan(tmp_path, f"{args}FROM debian AS base\nRUN apt-get install -y tar\nFROM {base}\n")
    assert [p["lifecycle"] for p in found["os_packages"]] == ["run"]


def test_an_onbuild_install_is_a_gap(tmp_path):
    found = scan(tmp_path, "FROM debian\nONBUILD RUN apt-get install -y tar\nONBUILD COPY . .\n")
    assert found["os_packages"] == [] and gaps(found) == [2]


def test_what_is_not_a_plain_name_is_a_gap(tmp_path):
    found = scan(
        tmp_path,
        "FROM fedora\n"
        "RUN dnf install -y $PKGS https://bob:hunter2@example.test/y.rpm ./a.deb @development\n"
        "RUN apt-get install -y linux-headers-$(uname -r) $( cat list ) `cat other list`\n"
        "RUN <<EOF\n"
        "apt-get install -y hidden\n"
        "EOF\n"
        'RUN ["apk", "add", "curl"]\n'
        'RUN bash -c "apt-get install -y inner"\n'
        "COPY <<EOF /entry.sh\n"
        "RUN apt-get install -y file-content\n"
        "EOF\n"
        "RUN apk add " + "x" * 300 + "!\n",
    )
    assert found["os_packages"] == []
    assert gaps(found) == [2, 3, 4, 7, 8, 12]  # one record per line


@pytest.mark.parametrize(
    "line",
    [
        "apt-get update",
        "apt-get -c",
        "rm -rf /var/lib/apt/lists/*",
        "pip install x",
        "apt-get remove -y curl",
        'echo "no installer" && true',
        "cat <<EOF > /etc/motd\nhello\nEOF",
        '["echo", "hello"]',
        "[" * 100_000,
    ],
)
def test_commands_that_install_nothing(tmp_path, line):
    found = scan(tmp_path, f"FROM debian\nRUN {line}\n")
    assert found == {"os_packages": [], "os_package_gaps": []}


@pytest.mark.parametrize(
    "line",
    [
        "apt-get install -y curl >out 2>&1 jq && echo done",
        "apt-get install -y >> /var/log/x curl 2>/dev/null jq",
        "apt-get install -y curl &> out jq",
        ">out apt-get install -y curl <in jq >|out",
    ],
)
def test_the_words_after_a_redirection_are_read(tmp_path, line):
    found = scan(tmp_path, f"FROM debian\nRUN {line}\n")
    assert [p["name"] for p in found["os_packages"]] == ["curl", "jq"]
    assert found["os_package_gaps"] == []


def test_a_file_too_large_to_read_is_a_gap(tmp_path):
    found = scan(tmp_path, "FROM debian\nRUN apt-get install -y curl\n" + "#" * 2_000_000)
    assert found["os_packages"] == []
    assert gaps(found) == [1]


def test_the_scan_holds_the_packages_of_every_dockerfile(tmp_path):
    root = build_repo(
        tmp_path,
        {
            "Dockerfile": "RUN apt-get install -y early\nFROM debian\nRUN apt-get install -y curl\n",
            "tests/Dockerfile": "FROM alpine\nRUN apk add $X jq\n",
            "notes.txt": "RUN apt-get install -y no\n",
        },
    )
    findings = build_scan(root)["findings"]
    assert [(p["name"], p["path_class"]) for p in findings["os_packages"]] == [("curl", "first-party"), ("jq", "test")]
    assert [(g["file"], g["line"]) for g in findings["os_package_gaps"]] == [("Dockerfile", 1), ("tests/Dockerfile", 2)]


@pytest.mark.parametrize(
    "line, names, gapped",
    [
        # A colon is an architecture only at the end of a name; a URL is never cut into one.
        ("apt-get install -y https://example.test/x.deb git+https://example.test/r ftp://example.test/y", [], True),
        ("apt-get install -y 'https://example.test/x.deb?sha=1' curl:arm64=1:8.5", ["curl"], True),
        ("dnf install -y -x a --exclude b jq", ["jq"], False),
        ("dnf install --repo a --repoid b --disableplugin c --enableplugin d --forcearch e jq", ["jq"], False),
        ("apt-get install -y curl- wget:amd64- jq", ["jq"], False),
        ("echo apt-get install -y a && printf '%s' 'apt-get install b'; if x; then echo apk add c; fi", [], False),
        ("apk add ./a.apk b.apk && dnf install c.rpm && apt install d.deb", [], True),
        ('dnf -y groupinstall "Development Tools"', [], True),
        ("yum group -y install core", [], True),
        ("microdnf module install nodejs:20", [], True),
    ],
)
def test_nothing_is_guessed(tmp_path, line, names, gapped):
    found = scan(tmp_path, f"FROM debian\nRUN {line}\n")
    assert [p["name"] for p in found["os_packages"]] == names
    assert gaps(found) == ([2] if gapped else [])


def test_no_password_reaches_the_findings(tmp_path):
    found = scan(
        tmp_path,
        "FROM fedora\n"
        'RUN bash -c "curl -u bob:hunter-flag example.test && dnf install -y jq"\n'
        "RUN TOKEN=hunter-env dnf -y groupinstall core\n"
        "RUN dnf install -y https://bob:hunter-url@example.test/x.rpm\n",
    )
    assert gaps(found) == [2, 3, 4]
    assert "hunter" not in json.dumps(found)


def test_many_flags_are_read_in_linear_time(tmp_path):
    start = time.monotonic()
    scan(tmp_path, "FROM debian\nRUN " + "--a " * 100_000 + "true\n")
    assert time.monotonic() - start < 30  # a loaded machine; reading the flags again for each takes far longer


def test_the_gaps_of_one_file_are_capped(tmp_path):
    found = scan(tmp_path, "FROM debian\nRUN apt-get install \\\n" + "$X \\\n" * 1_001 + "\n")
    assert len(found["os_package_gaps"]) == 1_000


def test_a_version_that_is_not_a_version_is_dropped(tmp_path):
    found = install(tmp_path, f"apt-get install -y aa=1:2.3-4+deb12u1~bpo bb='1.0,--x=<b>' cc={'1' * 101}")
    assert [(name, version) for name, version, _ in found] == [
        ("aa", "1:2.3-4+deb12u1~bpo"),
        ("bb", None),
        ("cc", None),
    ]


def test_a_stage_alias_that_is_not_a_name_is_its_index(tmp_path):
    found = scan(tmp_path, "FROM debian AS <b>\nRUN apt-get install -y jq\nFROM <b>\n")
    assert [(p["stage"], p["lifecycle"]) for p in found["os_packages"]] == [("0", "run")]


@pytest.mark.parametrize(
    "line",
    [
        "xargs apt-get install -y < list.txt",
        "xargs -a list.txt apt-get install -y",
        "apk add --no-cache",
    ],
)
def test_an_install_that_names_no_package_is_a_gap(tmp_path, line):
    found = scan(tmp_path, f"FROM debian\nRUN {line}\n")
    assert found["os_packages"] == [] and gaps(found) == [2]


def test_the_packages_of_one_file_are_capped(tmp_path):
    found = scan(tmp_path, "FROM debian\nRUN apt-get install \\\n" + "jq \\\n" * 5_002 + "\n")
    assert len(found["os_packages"]) == 5_000
    assert gaps(found) == [5_003]
