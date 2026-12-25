import os
import pathlib
import shlex
from unittest import mock

import pytest
from click.testing import CliRunner

from datasette import cli
from datasette.version import __version__


class CaptureDockerfile:
    def __call__(self, _):
        self.captured = (pathlib.Path() / "Dockerfile").read_text()


EXPECTED_DOCKERFILE = """
FROM python:3.11.0-slim-bullseye
COPY . /app
WORKDIR /app

ENV DATASETTE_SECRET 'sekrit'
RUN pip install -U datasette==VERSION
RUN datasette inspect test.db --inspect-file inspect-data.json
ENV PORT {port}
EXPOSE {port}
CMD datasette serve --host 0.0.0.0 -i test.db --cors --inspect-file inspect-data.json --port $PORT
""".strip().replace("VERSION", __version__)


@pytest.mark.serial
@mock.patch("shutil.which")
@mock.patch("datasette.cli.call")
def test_package(mock_call, mock_which, tmp_path_factory):
    mock_which.return_value = True
    runner = CliRunner()
    capture = CaptureDockerfile()
    mock_call.side_effect = capture
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    result = runner.invoke(cli.cli, ["package", "test.db", "--secret", "sekrit"])
    assert result.exit_code == 0
    mock_call.assert_has_calls([mock.call(["docker", "build", "."])])
    assert EXPECTED_DOCKERFILE.format(port=8001) == capture.captured


@mock.patch("shutil.which")
@mock.patch("datasette.cli.call")
def test_package_with_port(mock_call, mock_which, tmp_path_factory):
    mock_which.return_value = True
    capture = CaptureDockerfile()
    mock_call.side_effect = capture
    runner = CliRunner()
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    result = runner.invoke(
        cli.cli, ["package", "test.db", "-p", "8080", "--secret", "sekrit"]
    )
    assert result.exit_code == 0
    assert EXPECTED_DOCKERFILE.format(port=8080) == capture.captured


@pytest.mark.serial
@mock.patch("shutil.which")
@mock.patch("datasette.cli.call")
def test_package_with_settings(mock_call, mock_which, tmp_path_factory):
    mock_which.return_value = True
    capture = CaptureDockerfile()
    mock_call.side_effect = capture
    runner = CliRunner()
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    result = runner.invoke(
        cli.cli,
        [
            "package",
            "test.db",
            "--extra-options",
            "--setting sql_time_limit_ms 1000",
            "--setting",
            "sql_time_limit_ms",
            "2500",
            "-s",
            "plugins.my-plugin.title",
            "It's $HOME",
        ],
    )
    assert result.exit_code == 0, result.output
    command = capture.captured.split("\nCMD ")[1]
    # Settings come after --extra-options, so they take priority
    assert shlex.split(command)[-11:] == [
        "--setting",
        "sql_time_limit_ms",
        "1000",
        "--setting",
        "sql_time_limit_ms",
        "2500",
        "--setting",
        "plugins.my-plugin.title",
        "It's $HOME",
        "--port",
        "$PORT",
    ]


@pytest.mark.parametrize(
    "command", (["package"], ["publish", "cloudrun"], ["publish", "heroku"])
)
@pytest.mark.parametrize(
    "settings,expected_error",
    (
        (
            ["-s", "sql_time_limit_ms", "fast", "-s", "default_page_size", "50"],
            "should be an integer",
        ),
        (
            ["-s", "default_page_size", "50", "-s", "force_https_urls", "maybe"],
            "should be on/off/true/false/1/0",
        ),
    ),
)
def test_invalid_setting(command, settings, expected_error):
    # Fails before anything is built or deployed
    result = CliRunner().invoke(cli.cli, [*command, __file__, *settings])
    assert result.exit_code == 2
    assert expected_error in result.output
