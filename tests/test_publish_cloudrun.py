import json
import os
import textwrap
from unittest import mock

import pytest
from click.testing import CliRunner

from datasette import cli
from datasette.version import __version__


@pytest.mark.serial
@mock.patch("shutil.which")
def test_publish_cloudrun_requires_gcloud(mock_which, tmp_path_factory):
    mock_which.return_value = False
    runner = CliRunner()
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    result = runner.invoke(cli.cli, ["publish", "cloudrun", "test.db"])
    assert result.exit_code == 1
    assert "Publishing to Google Cloud requires gcloud" in result.output


@mock.patch("shutil.which")
def test_publish_cloudrun_invalid_database(mock_which):
    mock_which.return_value = True
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["publish", "cloudrun", "woop.db"])
    assert result.exit_code == 2
    assert "Path 'woop.db' does not exist" in result.output


@pytest.mark.serial
@mock.patch("shutil.which")
@mock.patch("datasette.publish.cloudrun.check_output")
@mock.patch("datasette.publish.cloudrun.check_call")
@mock.patch("datasette.publish.cloudrun.get_existing_services")
def test_publish_cloudrun_prompts_for_service(
    mock_get_existing_services, mock_call, mock_output, mock_which, tmp_path_factory
):
    mock_get_existing_services.return_value = [
        {"name": "existing", "created": "2019-01-01", "url": "http://www.example.com/"}
    ]
    mock_output.return_value = "myproject"
    mock_which.return_value = True
    runner = CliRunner()
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    result = runner.invoke(
        cli.cli, ["publish", "cloudrun", "test.db"], input="input-service"
    )
    assert result.output.strip() == (
        "Please provide a service name for this deployment\n\n"
        "Using an existing service name will over-write it\n\n"
        "Your existing services:\n\n"
        "  existing - created 2019-01-01 - http://www.example.com/\n\n"
        "Service name: input-service"
    )
    assert result.exit_code == 0
    tag = "us-docker.pkg.dev/myproject/datasette/datasette-input-service"
    mock_call.assert_has_calls(
        [
            mock.call(
                "gcloud services enable artifactregistry.googleapis.com --project myproject --quiet",
                shell=True,
            ),
            mock.call(
                "gcloud artifacts repositories describe datasette --project myproject --location us --quiet",
                shell=True,
            ),
            mock.call(f"gcloud builds submit --tag {tag}", shell=True),
            mock.call(
                f"gcloud run deploy --allow-unauthenticated --platform=managed --image {tag} input-service --max-instances 1",
                shell=True,
            ),
        ]
    )


@pytest.mark.serial
@mock.patch("shutil.which")
@mock.patch("datasette.publish.cloudrun.check_output")
@mock.patch("datasette.publish.cloudrun.check_call")
def test_publish_cloudrun(mock_call, mock_output, mock_which, tmp_path_factory):
    mock_output.return_value = "myproject"
    mock_which.return_value = True
    runner = CliRunner()
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    result = runner.invoke(
        cli.cli, ["publish", "cloudrun", "test.db", "--service", "test"]
    )
    assert result.exit_code == 0
    tag = f"us-docker.pkg.dev/{mock_output.return_value}/datasette/datasette-test"
    mock_call.assert_has_calls(
        [
            mock.call(
                f"gcloud services enable artifactregistry.googleapis.com --project {mock_output.return_value} --quiet",
                shell=True,
            ),
            mock.call(
                f"gcloud artifacts repositories describe datasette --project {mock_output.return_value} --location us --quiet",
                shell=True,
            ),
            mock.call(f"gcloud builds submit --tag {tag}", shell=True),
            mock.call(
                f"gcloud run deploy --allow-unauthenticated --platform=managed --image {tag} test --max-instances 1",
                shell=True,
            ),
        ]
    )


@pytest.mark.serial
@mock.patch("shutil.which")
@mock.patch("datasette.publish.cloudrun.check_output")
@mock.patch("datasette.publish.cloudrun.check_call")
@pytest.mark.parametrize(
    "memory,cpu,timeout,min_instances,max_instances,expected_gcloud_args",
    [
        ["1Gi", None, None, None, None, "--memory 1Gi"],
        ["2G", None, None, None, None, "--memory 2G"],
        ["256Mi", None, None, None, None, "--memory 256Mi"],
        [
            "4",
            None,
            None,
            None,
            None,
            None,
        ],
        [
            "GB",
            None,
            None,
            None,
            None,
            None,
        ],
        [None, 1, None, None, None, "--cpu 1"],
        [None, 2, None, None, None, "--cpu 2"],
        [None, 3, None, None, None, None],
        [None, 4, None, None, None, "--cpu 4"],
        ["2G", 4, None, None, None, "--memory 2G --cpu 4"],
        [None, None, 1800, None, None, "--timeout 1800"],
        [None, None, None, 2, None, "--min-instances 2"],
        [None, None, None, 2, 4, "--min-instances 2 --max-instances 4"],
        [None, 2, None, None, 4, "--cpu 2 --max-instances 4"],
    ],
)
def test_publish_cloudrun_memory_cpu(
    mock_call,
    mock_output,
    mock_which,
    memory,
    cpu,
    timeout,
    min_instances,
    max_instances,
    expected_gcloud_args,
    tmp_path_factory,
):
    mock_output.return_value = "myproject"
    mock_which.return_value = True
    runner = CliRunner()
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    args = ["publish", "cloudrun", "test.db", "--service", "test"]
    if memory:
        args.extend(["--memory", memory])
    if cpu:
        args.extend(["--cpu", str(cpu)])
    if timeout:
        args.extend(["--timeout", str(timeout)])
    result = runner.invoke(cli.cli, args)
    if expected_gcloud_args is None:
        assert result.exit_code == 2
        return
    assert result.exit_code == 0
    tag = f"us-docker.pkg.dev/{mock_output.return_value}/datasette/datasette-test"
    expected_call = (
        "gcloud run deploy --allow-unauthenticated --platform=managed"
        f" --image {tag} test"
    )
    expected_build_call = f"gcloud builds submit --tag {tag}"
    if memory:
        expected_call += f" --memory {memory}"
    if cpu:
        expected_call += f" --cpu {cpu}"
    if timeout:
        expected_build_call += f" --timeout {timeout}"
    # max_instances defaults to 1
    expected_call += " --max-instances 1"
    mock_call.assert_has_calls(
        [
            mock.call(
                f"gcloud services enable artifactregistry.googleapis.com --project {mock_output.return_value} --quiet",
                shell=True,
            ),
            mock.call(
                f"gcloud artifacts repositories describe datasette --project {mock_output.return_value} --location us --quiet",
                shell=True,
            ),
            mock.call(expected_build_call, shell=True),
            mock.call(
                expected_call,
                shell=True,
            ),
        ]
    )


@pytest.mark.serial
@mock.patch("shutil.which")
@mock.patch("datasette.publish.cloudrun.check_output")
@mock.patch("datasette.publish.cloudrun.check_call")
def test_publish_cloudrun_plugin_secrets(
    mock_call, mock_output, mock_which, tmp_path_factory
):
    mock_which.return_value = True
    mock_output.return_value = "myproject"

    runner = CliRunner()
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    with open("metadata.yml", "w") as fp:
        fp.write(textwrap.dedent("""
            title: Hello from metadata YAML
            plugins:
              datasette-auth-github:
                foo: bar
            """).strip())
    result = runner.invoke(
        cli.cli,
        [
            "publish",
            "cloudrun",
            "test.db",
            "--metadata",
            "metadata.yml",
            "--service",
            "datasette",
            "--plugin-secret",
            "datasette-auth-github",
            "client_id",
            "x-client-id",
            "--show-files",
            "--secret",
            "x-secret",
        ],
    )
    assert result.exit_code == 0
    dockerfile = (
        result.output.split("==== Dockerfile ====\n")[1]
        .split("\n====================\n")[0]
        .strip()
    )
    expected = (
        textwrap.dedent(
            r"""
    FROM python:3.11.0-slim-bullseye
    COPY . /app
    WORKDIR /app

    ENV DATASETTE_AUTH_GITHUB_CLIENT_ID 'x-client-id'
    ENV DATASETTE_SECRET 'x-secret'
    RUN pip install -U datasette==VERSION
    RUN datasette inspect test.db --inspect-file inspect-data.json
    ENV PORT 8001
    EXPOSE 8001
    CMD datasette serve --host 0.0.0.0 -i test.db --cors --inspect-file inspect-data.json --metadata metadata.json --setting force_https_urls on --config config.json --port $PORT"""
        )
        .strip()
        .replace("VERSION", __version__)
    )
    assert dockerfile == expected
    metadata = (
        result.output.split("=== metadata.json ===\n")[1]
        .split("\n==== Dockerfile ====\n")[0]
        .strip()
    )
    assert json.loads(metadata) == {
        "title": "Hello from metadata YAML",
        "plugins": {
            "datasette-auth-github": {
                "client_id": {"$env": "DATASETTE_AUTH_GITHUB_CLIENT_ID"},
                "foo": "bar",
            },
        },
    }
    config = (
        result.output.split("=== config.json ===\n")[1]
        .split("\n=== metadata.json ===\n")[0]
        .strip()
    )
    assert json.loads(config) == {
        "plugins": {"datasette-publish-cloudrun": {"content_length_workaround": True}}
    }


@pytest.mark.serial
@mock.patch("shutil.which")
@mock.patch("datasette.publish.cloudrun.check_output")
@mock.patch("datasette.publish.cloudrun.check_call")
def test_publish_cloudrun_apt_get_install(
    mock_call, mock_output, mock_which, tmp_path_factory
):
    mock_which.return_value = True
    mock_output.return_value = "myproject"

    runner = CliRunner()
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    result = runner.invoke(
        cli.cli,
        [
            "publish",
            "cloudrun",
            "test.db",
            "--service",
            "datasette",
            "--show-files",
            "--secret",
            "x-secret",
            "--apt-get-install",
            "ripgrep",
            "--spatialite",
        ],
    )
    assert result.exit_code == 0
    dockerfile = (
        result.output.split("==== Dockerfile ====\n")[1]
        .split("\n====================\n")[0]
        .strip()
    )
    expected = textwrap.dedent(r"""
    FROM python:3.11.0-slim-bullseye
    COPY . /app
    WORKDIR /app

    RUN apt-get update && \
        apt-get install -y ripgrep python3-dev gcc libsqlite3-mod-spatialite && \
        rm -rf /var/lib/apt/lists/*

    ENV DATASETTE_SECRET 'x-secret'
    ENV SQLITE_EXTENSIONS '/usr/lib/x86_64-linux-gnu/mod_spatialite.so'
    RUN pip install -U datasette==VERSION
    RUN datasette inspect test.db --inspect-file inspect-data.json
    ENV PORT 8001
    EXPOSE 8001
    CMD datasette serve --host 0.0.0.0 -i test.db --cors --inspect-file inspect-data.json --setting force_https_urls on --config config.json --port $PORT
    """).strip().replace("VERSION", __version__)
    assert dockerfile == expected


@pytest.mark.serial
@mock.patch("shutil.which")
@mock.patch("datasette.publish.cloudrun.check_output")
@mock.patch("datasette.publish.cloudrun.check_call")
@pytest.mark.parametrize(
    "extra_options,expected",
    [
        ("", "--setting force_https_urls on --config config.json"),
        (
            "--setting base_url /foo",
            "--setting base_url /foo --setting force_https_urls on --config config.json",
        ),
        (
            "--setting force_https_urls off",
            "--setting force_https_urls off --config config.json",
        ),
        # A config file passed by the user is left alone
        (
            "--config custom.json",
            "--config custom.json --setting force_https_urls on",
        ),
    ],
)
def test_publish_cloudrun_extra_options(
    mock_call, mock_output, mock_which, extra_options, expected, tmp_path_factory
):
    mock_which.return_value = True
    mock_output.return_value = "myproject"

    runner = CliRunner()
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    result = runner.invoke(
        cli.cli,
        [
            "publish",
            "cloudrun",
            "test.db",
            "--service",
            "datasette",
            "--show-files",
            "--extra-options",
            extra_options,
        ],
    )
    assert result.exit_code == 0
    dockerfile = (
        result.output.split("==== Dockerfile ====\n")[1]
        .split("\n====================\n")[0]
        .strip()
    )
    last_line = dockerfile.split("\n")[-1]
    extra_options = (
        last_line.split("--inspect-file inspect-data.json")[1]
        .split("--port")[0]
        .strip()
    )
    assert extra_options == expected


@pytest.mark.serial
@mock.patch("shutil.which")
@mock.patch("datasette.publish.cloudrun.check_output")
@mock.patch("datasette.publish.cloudrun.check_call")
def test_publish_cloudrun_settings(
    mock_call, mock_output, mock_which, tmp_path_factory
):
    mock_which.return_value = True
    mock_output.return_value = "myproject"

    runner = CliRunner()
    os.chdir(tmp_path_factory.mktemp("runner"))
    with open("test.db", "w") as fp:
        fp.write("data")
    result = runner.invoke(
        cli.cli,
        [
            "publish",
            "cloudrun",
            "test.db",
            "--service",
            "datasette",
            "--show-files",
            "--setting",
            "sql_time_limit_ms",
            "2500",
            "--setting",
            "force_https_urls",
            "off",
        ],
    )
    assert result.exit_code == 0, result.output
    # The last value wins, so this overrides the default of force_https_urls on
    assert (
        "--setting force_https_urls on --config config.json "
        "--setting sql_time_limit_ms 2500 --setting force_https_urls off "
        "--port $PORT"
    ) in result.output


@pytest.mark.parametrize(
    "config,limit,expect_content_length",
    [
        # Enabled, response at or over the limit: no content-length
        ({"content_length_workaround": True}, 100, False),
        # Enabled, response under the limit: content-length is kept
        ({"content_length_workaround": True}, 10**9, True),
        # Not enabled: content-length is always kept
        ({"content_length_workaround": False}, 100, True),
        (None, 100, True),
    ],
)
async def test_content_length_workaround(
    tmp_path, monkeypatch, config, limit, expect_content_length
):
    import sqlite3

    from datasette.app import Datasette
    from datasette.publish import cloudrun

    monkeypatch.setattr(cloudrun, "CONTENT_LENGTH_LIMIT", limit)
    path = str(tmp_path / "data.db")
    conn = sqlite3.connect(path)
    conn.execute("create table t (id integer primary key)")
    conn.close()
    expected_bytes = (tmp_path / "data.db").read_bytes()
    # The plugins block in metadata must not replace the one in config
    datasette = Datasette(
        [],
        immutables=[path],
        metadata={"plugins": {"datasette-other-plugin": {"foo": "bar"}}},
        config=(
            {"plugins": {"datasette-publish-cloudrun": config}} if config else None
        ),
    )
    response = await datasette.client.get("/data.db")
    assert response.status_code == 200
    assert response.content == expected_bytes
    assert "transfer-encoding" not in response.headers
    assert ("content-length" in response.headers) is expect_content_length
    assert datasette.plugin_config("datasette-other-plugin") == {"foo": "bar"}
