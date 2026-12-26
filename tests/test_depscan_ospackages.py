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
    return [(g["line"], g["text"]) for g in found["os_package_gaps"]]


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
    assert gaps(found) == [
        (2, "$PKGS"),
        (2, "https://example.test/y.rpm"),
        (2, "./a.deb"),
        (2, "@development"),
        (3, "linux-headers-$(uname -r)"),
        (3, "$( cat list )"),
        (3, "`cat other list`"),
        (4, "RUN <<EOF"),
        (7, 'RUN ["apk", "add", "curl"]'),
        (8, '"apt-get install -y inner"'),
        (12, "x" * 200),
    ]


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


def test_a_redirection_ends_the_list(tmp_path):
    found = scan(tmp_path, "FROM debian\nRUN apt-get install -y curl >out 2>&1 && apk add jq 2>/dev/null\n")
    assert [p["name"] for p in found["os_packages"]] == ["curl", "jq"]
    assert found["os_package_gaps"] == []


def test_a_file_too_large_to_read_is_a_gap(tmp_path):
    found = scan(tmp_path, "FROM debian\nRUN apt-get install -y curl\n" + "#" * 2_000_000)
    assert found["os_packages"] == []
    assert gaps(found) == [(1, "file is over 2000000 bytes and was not read")]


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
    "line, names, gap_texts",
    [
        # A colon is an architecture only at the end of a name; a URL is never cut into one.
        (
            "apt-get install -y https://example.test/x.deb git+https://example.test/r ftp://example.test/y",
            [],
            ["https://example.test/x.deb", "git+https://example.test/r", "ftp://example.test/y"],
        ),
        (
            "apt-get install -y 'https://example.test/x.deb?sha=1' curl:arm64=1:8.5",
            ["curl"],
            ["'https://example.test/x.deb?sha=1'"],
        ),
        ("dnf install -y -x a --exclude b jq", ["jq"], []),
        ("dnf install --repo a --repoid b --disableplugin c --enableplugin d --forcearch e jq", ["jq"], []),
        ("apt-get install -y curl- wget:amd64- jq", ["jq"], []),
        ("echo apt-get install -y a && printf '%s' 'apt-get install b'; if x; then echo apk add c; fi", [], []),
        ("apk add ./a.apk b.apk && dnf install c.rpm && apt install d.deb", [], ["./a.apk", "b.apk", "c.rpm", "d.deb"]),
        ('dnf -y groupinstall "Development Tools"', [], ['dnf -y groupinstall "Development Tools"']),
        (
            "yum group -y install core && microdnf module install nodejs:20",
            [],
            [
                "yum group -y install core",
                "microdnf module install nodejs:20",
            ],
        ),
        ('dnf install https://u:"s3cr3t"@h.test/x.rpm', [], ["https://h.test/x.rpm"]),
        ('dnf install https://u:"s3/cr3t"@h.test/x.rpm', [], ["https://"]),
        ('dnf install https://u:"s3 cr3t"@h.test/x.rpm', [], ["https://"]),
        ("dnf install https://u:s3@cr/3t@h.test/x.rpm", [], ["https://"]),
    ],
)
def test_nothing_is_guessed_and_no_password_is_kept(tmp_path, line, names, gap_texts):
    found = scan(tmp_path, f"FROM debian\nRUN {line}\n")
    assert [p["name"] for p in found["os_packages"]] == names
    assert [g["text"] for g in found["os_package_gaps"]] == gap_texts


def test_many_flags_are_read_in_linear_time(tmp_path):
    start = time.monotonic()
    scan(tmp_path, "FROM debian\nRUN " + "--a " * 100_000 + "true\n")
    assert time.monotonic() - start < 3


def test_the_gaps_of_one_file_are_capped(tmp_path):
    found = scan(tmp_path, "FROM debian\nRUN apt-get install " + "$X " * 1_001 + "\n")
    assert len(found["os_package_gaps"]) == 1_000
