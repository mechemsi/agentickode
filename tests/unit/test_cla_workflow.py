# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Run the scripts of the CLA workflow against a stand-in for the GitHub API."""

import base64
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = yaml.safe_load(
    (Path(__file__).parents[2] / ".github" / "workflows" / "cla.yml").read_text()
)
SENTENCE = WORKFLOW["env"]["SENTENCE"]
OWNER = {"login": "mechemsi", "id": 1, "type": "User"}
NEW = {"login": "new", "id": 7, "type": "User"}
OTHER = {"login": "other", "id": 8, "type": "User"}
BOT = {"login": "dependabot[bot]", "id": 9, "type": "Bot"}

_RUN = """
const { payload, commits, files, polls, busy, script } = JSON.parse(require('fs').readFileSync(0));
const result = { failed: null, saved: null, reran: [] };
globalThis.setTimeout = (done) => setImmediate(done);
const next = (list) => (list.length > 1 ? list.shift() : list[0]);
const refuse = (status) => { throw Object.assign(new Error('refused'), { status }); };
const repos = {
  getContent: async () => ({ data: { content: files[0], sha: files[0] } }),
  createOrUpdateFileContents: async (args) => {
    if (files.length > 1) { files.shift(); refuse(409); }
    result.saved = args;
  },
};
const pulls = { listCommits: 'commits', get: async () => ({ data: { head: { sha: 'h' } } }) };
const actions = {
  listWorkflowRuns: async () => ({ data: { workflow_runs: next(polls) } }),
  reRunWorkflow: async ({ run_id }) => {
    if (busy.includes(run_id)) { busy.splice(busy.indexOf(run_id), 1); refuse(403); }
    result.reran.push(run_id);
  },
};
const github = { rest: { repos, pulls, actions }, paginate: async () => commits };
const context = { repo: { owner: 'o', repo: 'r' }, payload };
const core = { setFailed: (text) => { result.failed = text; }, notice: () => {} };
const run = Object.getPrototypeOf(async () => {}).constructor;
new run('github', 'context', 'core', script)(github, context, core)
  .then(() => console.log(JSON.stringify(result)));
"""


def _workflow_run(number: int, conclusion: str | None = "failure") -> dict:
    status = "completed" if conclusion else "in_progress"
    return {"id": number, "status": status, "conclusion": conclusion}


def _file(signed: tuple) -> str:
    content = {"signedContributors": [{"id": number} for number in signed]}
    return base64.b64encode(json.dumps(content).encode()).decode()


def _run(job: str, payload: dict, authors: list, *signed: tuple, polls=((),), busy=()) -> dict:
    """`signed` and `polls`: what the file and the list of runs hold, one after the other."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node")
    [step] = WORKFLOW["jobs"][job]["steps"]
    given = {
        "payload": {"repository": {"id": 3, "html_url": "https://example.com/o/r"}} | payload,
        "commits": [{"sha": "0123456789", "author": author} for author in authors],
        "files": [_file(ids) for ids in signed],
        "polls": polls,
        "busy": busy,
        "script": step["with"]["script"],
    }
    done = subprocess.run(
        [node, "-e", _RUN],
        input=json.dumps(given),
        env=WORKFLOW["env"] | step.get("env", {}),
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _check(user: dict, authors: list, signed: tuple = (), commits: int | None = None) -> str | None:
    pull = {"number": 2, "user": user, "commits": commits or len(authors)}
    return _run("cla", {"pull_request": pull}, authors, signed)["failed"]


def _comment(user: dict, *signed: tuple, body: str = SENTENCE, **runs) -> dict:
    comment = {"id": 4, "body": body, "user": user, "created_at": "2026-12-25T00:00:00Z"}
    payload = {"comment": comment, "issue": {"number": 2, "user": NEW}}
    return _run("sign", payload, [NEW], *(signed or ((),)), **runs)


def _saved_ids(result: dict) -> list[int]:
    content = json.loads(base64.b64decode(result["saved"]["content"]))
    return [signature["id"] for signature in content["signedContributors"]]


def test_the_check_passes_when_all_signed_or_need_not():
    assert _check(OWNER, [OWNER, BOT]) is None
    assert _check(NEW, [NEW, OTHER], signed=(7, 8)) is None


def test_the_check_names_who_did_not_sign_and_what_to_write():
    failed = _check(NEW, [NEW, OTHER], signed=(8,))
    assert "Not signed yet: new." in failed
    assert SENTENCE in failed


def test_commits_in_the_name_of_someone_else_do_not_help():
    assert "Not signed yet: new." in _check(NEW, [OWNER])
    assert "no GitHub account: 01234567" in _check(OWNER, [None])
    assert "more commits" in _check(OWNER, [OWNER], commits=300)


def test_a_signature_is_added_and_the_check_runs_again():
    result = _comment(NEW, (8,), polls=[[_workflow_run(5)]])
    assert _saved_ids(result) == [8, 7]
    assert result["saved"]["branch"] == "cla-signatures"
    assert result["reran"] == [5]
    assert result["failed"] is None


def test_a_signature_stored_at_the_same_time_is_kept():
    assert _saved_ids(_comment(NEW, (), (8,), (8, 9))) == [8, 9, 7]


def test_every_failed_check_of_the_commit_runs_again():
    runs = [_workflow_run(5, "success"), _workflow_run(6), _workflow_run(7)]
    assert _comment(NEW, polls=[runs])["reran"] == [6, 7]


def test_a_check_that_is_still_running_is_waited_for():
    still_running = [_workflow_run(5, None)]
    assert _comment(NEW, polls=[still_running, [_workflow_run(5)]])["reran"] == [5]
    assert _comment(NEW, polls=[still_running, [_workflow_run(5, "success")]])["reran"] == []
    assert "by hand" in _comment(NEW, polls=[still_running])["failed"]


def test_a_check_that_another_signature_started_again_is_looked_at_again():
    polls = [[_workflow_run(5)], [_workflow_run(5, None)], [_workflow_run(5)]]
    assert _comment(NEW, polls=polls, busy=[5])["reran"] == [5]


def test_other_comments_sign_nothing():
    assert _comment(OTHER)["saved"] is None
    assert _comment(NEW, body=f"> {SENTENCE}")["saved"] is None
    assert _comment(NEW, (7,))["saved"] is None


def test_no_job_uses_code_of_the_pull_request():
    assert "pull_request_target" not in WORKFLOW[True]  # YAML reads the key "on" as true
    for job in WORKFLOW["jobs"].values():
        assert [step["uses"].split("@")[0] for step in job["steps"]] == ["actions/github-script"]
    assert "write" not in WORKFLOW["jobs"]["cla"]["permissions"].values()
