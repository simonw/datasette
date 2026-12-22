import os
import pathlib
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


@pytest.mark.parametrize(
    "suffix, config", [(".yaml", b"settings:\n  max_returned_rows: 42\n"), (".json", b"{}")]
)
@mock.patch("shutil.which", return_value=True)
@mock.patch("datasette.cli.call")
def test_package_with_config(mock_call, mock_which, tmp_path, monkeypatch, suffix, config):
    monkeypatch.chdir(tmp_path)
    pathlib.Path("test.db").touch()
    config_source = pathlib.Path(f"deployment settings{suffix}")
    config_source.write_bytes(config)
    pathlib.Path("metadata.json").write_text('{"title": "Example"}')

    def capture(_):
        assert pathlib.Path(f"config{suffix}").read_bytes() == config
        assert pathlib.Path("metadata.json").exists()
        command = pathlib.Path("Dockerfile").read_text().splitlines()[-1]
        assert f"--config config{suffix}" in command
        assert "--metadata metadata.json" in command

    mock_call.side_effect = capture
    result = CliRunner().invoke(
        cli.cli,
        ["package", "test.db", "-c", str(config_source), "-m", "metadata.json"],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
