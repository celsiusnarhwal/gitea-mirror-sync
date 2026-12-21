import typing as t

import durationpy
import hachitool
import httpx2 as httpx
import tenacity
from pydantic import BeforeValidator, HttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict, NoDecode
from tenacity import retry

Duration = t.Annotated[
    float, BeforeValidator(lambda v: durationpy.from_str(v).total_seconds())
]


class Inputs(BaseSettings):
    model_config = SettingsConfigDict(validate_default=True)

    url: HttpUrl
    token: SecretStr
    repos: t.Annotated[list[str], BeforeValidator(lambda v: v.split()), NoDecode]
    wait_until_finished: bool = False
    timeout: Duration = "5m"  # ty: ignore[invalid-assignment]
    poll: Duration = "1s"  # ty: ignore[invalid-assignment]


inputs = Inputs()


@retry(
    retry=tenacity.retry_if_result(lambda v: v is False),
    stop=tenacity.stop_after_delay(inputs.timeout),
    wait=tenacity.wait_fixed(inputs.poll),
    retry_error_callback=lambda _: hachitool.fail(
        "All repositories did not finish syncing in time"
    ),
)
def wait(gm: httpx.Client, repo_ids: list[str]):
    repos = gm.get("/github/repositories").raise_for_status().json()["repositories"]
    return all(r["status"] == "synced" for r in repos if r["id"] in repo_ids)


client = httpx.Client(
    base_url=str(inputs.url) + "/api",
    headers={"x-api-key": inputs.token.get_secret_value()},
)

gm_repos = client.get("/github/repositories").raise_for_status().json()["repositories"]
repository_ids = []

for repo in inputs.repos:
    try:
        repository_ids.append(
            next(
                r
                for r in gm_repos
                if r["fullName"] == repo and r["status"] in ["syncing", "synced"]
            )
        )
    except StopIteration:
        hachitool.fail(
            f"No repository named {repo} is being synced by the Gitea Mirror instances at {inputs.url}"
        )

hachitool.notice(str(repository_ids))
client.post("/job/sync-repo", json={"repositoryIds": repository_ids}).raise_for_status()

if inputs.wait_until_finished:
    wait(client, repository_ids)
