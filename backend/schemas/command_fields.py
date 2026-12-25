# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Field types for request values that end up in commands on a server."""

from typing import Annotated

from pydantic import AfterValidator

from backend.services.command_values import (
    validate_name,
    validate_path,
    validate_project_id,
    validate_repo_name,
)
from backend.services.workspace.usernames import validate_username

RepoName = Annotated[str, AfterValidator(validate_repo_name)]
ProjectId = Annotated[str, AfterValidator(validate_project_id)]
ToolName = Annotated[str, AfterValidator(validate_name)]
UserName = Annotated[str, AfterValidator(lambda v: validate_username(v, field="username"))]

# The forms send an empty string for a field the user cleared.
OptionalUserName = Annotated[
    str, AfterValidator(lambda v: validate_username(v, field="username") if v else v)
]
OptionalPath = Annotated[str, AfterValidator(lambda v: validate_path(v) if v else v)]
