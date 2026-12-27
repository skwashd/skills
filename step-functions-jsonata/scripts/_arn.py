"""
Classify a Task `Resource` by Step Functions service-integration pattern.

One classifier shared by graph analysis and the test-state helper, so they
cannot disagree. Patterns are matched only within the resource types that
carry them:

  - `.sync` / `.sync:2` and `.waitForTaskToken` are suffixes of optimised
    or SDK integration ARNs (`arn:aws:states:::service:action...`).
  - An activity is `arn:aws:states:<region>:<account>:activity:<name>`.

Anything else, including a direct Lambda function ARN with a version or
alias qualifier (`...:function:fn:2`), is request-response.
"""
from __future__ import annotations

import re

REQUEST_RESPONSE = "request-response"
SYNC = "sync"
CALLBACK = "callback"
ACTIVITY = "activity"

_INTEGRATION = re.compile(r"^arn:aws[a-z\-]*:states:::[A-Za-z0-9\-]+:")
_SYNC_SUFFIX = re.compile(r"\.sync(:2)?$")
_ACTIVITY = re.compile(r"^arn:aws[a-z\-]*:states:[a-z0-9\-]+:\d{12}:activity:")


def integration_pattern(resource: object) -> str:
    if not isinstance(resource, str):
        return REQUEST_RESPONSE
    if _ACTIVITY.match(resource):
        return ACTIVITY
    if _INTEGRATION.match(resource):
        if _SYNC_SUFFIX.search(resource):
            return SYNC
        if resource.endswith(".waitForTaskToken"):
            return CALLBACK
    return REQUEST_RESPONSE
