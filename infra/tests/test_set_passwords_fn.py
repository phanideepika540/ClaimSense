"""The password-setter Lambda, run locally against fake AWS clients."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from claimsense_infra.set_passwords_fn import handler  # noqa: E402

SECRETS = {"arn:carol": "Pw-carol-123456", "arn:alice": "Pw-alice-123456"}


class FakeSM:
    def get_secret_value(self, SecretId):
        return {"SecretString": SECRETS[SecretId]}


class FakeIdp:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def admin_set_user_password(self, **kw):
        if self.fail:
            raise RuntimeError("InvalidPasswordException: Password does not conform to policy")
        self.calls.append(kw)


def _event(kind="Create"):
    return {"RequestType": kind, "ResourceProperties": {"UserPoolId": "us-east-1_X", "Users": [
        {"Username": "carol", "SecretArn": "arn:carol"}, {"Username": "alice", "SecretArn": "arn:alice"}]}}


def _run(event, idp):
    answers = []
    handler(event, None, sm=FakeSM(), idp=idp,
            respond=lambda e, c, status, data, pid, reason=None: answers.append((status, pid, reason)))
    return answers


def test_sets_every_password_permanently(capsys):
    idp = FakeIdp()
    assert _run(_event(), idp) == [("SUCCESS", "claimsense-pilot-passwords", None)]
    assert idp.calls == [
        {"UserPoolId": "us-east-1_X", "Username": "carol", "Password": "Pw-carol-123456", "Permanent": True},
        {"UserPoolId": "us-east-1_X", "Username": "alice", "Password": "Pw-alice-123456", "Permanent": True}]
    out = capsys.readouterr().out
    assert "carol" in out and not any(pw in out for pw in SECRETS.values())


def test_delete_touches_nothing():
    idp = FakeIdp()
    assert _run(_event("Delete") | {"PhysicalResourceId": "p1"}, idp) == [("SUCCESS", "p1", None)]
    assert idp.calls == []


def test_failure_still_answers_cloudformation_without_the_password(capsys):
    [(status, _, reason)] = _run(_event(), FakeIdp(fail=True))
    assert status == "FAILED" and "InvalidPasswordException" in reason
    text = reason + capsys.readouterr().out
    assert not any(pw in text for pw in SECRETS.values())
