from dataclasses import dataclass
import json
import re
import tomllib

from .git import FlowError, git


FILENAME = ".mergebound.toml"


@dataclass(frozen=True)
class Config:
    remote: str
    integration: str
    checks: tuple[str, ...]

    def validate(self, root):
        if not isinstance(self.remote, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", self.remote):
            raise FlowError("The remote must be a named Git remote such as origin.")
        if not isinstance(self.integration, str) or not self.integration:
            raise FlowError("Specify an integration branch.")
        if self.integration == "feature" or self.integration.startswith("feature/"):
            raise FlowError("The integration branch cannot use the reserved feature branch namespace.")
        git(root, "check-ref-format", f"refs/heads/{self.integration}", label="Integration branch validation")
        if not self.checks or any(
            not isinstance(check, str) or not check.strip() or re.search(r"[\x00-\x1f\x7f]", check)
            for check in self.checks
        ):
            raise FlowError("Configure at least one nonempty, single-line check command.")
        return self

    def target(self):
        return self.remote, self.integration

    def write(self, root):
        checks = "".join(f"    {json.dumps(check, ensure_ascii=False)},\n" for check in self.checks)
        with (root / FILENAME).open("x", encoding="utf-8") as output:
            output.write(
                f"remote = {json.dumps(self.remote)}\n"
                f"integration = {json.dumps(self.integration, ensure_ascii=False)}\n"
                f"checks = [\n{checks}]\n"
            )


def committed_config(root, commit):
    try:
        content = git(root, "show", f"{commit}:{FILENAME}", label=f"Read {FILENAME} at {commit}")
        fields = tomllib.loads(content)
        if fields.keys() != {"remote", "integration", "checks"} or not isinstance(fields["checks"], list):
            raise FlowError(f"{FILENAME} must define remote, integration and a checks array.")
        return Config(fields["remote"], fields["integration"], tuple(fields["checks"])).validate(root)
    except tomllib.TOMLDecodeError as error:
        raise FlowError(f"Invalid {FILENAME}: {error}") from error
