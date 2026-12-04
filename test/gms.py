"""Shared SSAFY GMS client and Markdown contracts for the agent test runners."""

import json
import os
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

TEST_DIR = Path(__file__).resolve().parent
ROOT_DIR = TEST_DIR.parent
DOCS_DIR = TEST_DIR / "docs"
SMALL_DIR = TEST_DIR / "SmallOutput"
LARGE_DIR = TEST_DIR / "LargeOutput"
MANIFEST_NAME = "_batch.md"
DEFAULT_MODEL = "gpt-6-sol"
ENDPOINT = "https://gms.ssafy.io/gmsapi/api.openai.com/v1/responses"
BATCH_HEADERS = ("기업 ID", "실행 상태", "Small 평가 문서")
EXECUTION_STATES = {"COMPLETED", "FAILED", "NOT_EVALUATED"}


class RunError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _load_key():
    if key := os.environ.get("GMS_KEY", "").strip():
        return key
    for folder in (TEST_DIR, ROOT_DIR):
        path = folder / ".env"
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            match = re.fullmatch(r"\s*(?:export\s+)?GMS_KEY\s*=\s*(.*?)\s*", line)
            if not match:
                continue
            value = re.split(r"\s+#", match.group(1), maxsplit=1)[0].strip()
            if len(value) >= 2 and value[0] in "'\"" and value[-1] == value[0]:
                value = value[1:-1]
            if value:
                return value
    raise RunError("GMS_KEY를 환경 변수, test/.env 또는 루트 .env에 설정하세요.")


class GMSClient:
    def __init__(self, model=DEFAULT_MODEL):
        self._key = _load_key()
        self._model = model
        self._opener = build_opener(NoRedirect())

    def complete(self, instructions, input_text):
        payload = {
            "model": self._model,
            "instructions": instructions,
            "input": input_text,
            "store": False,
        }
        request = Request(
            ENDPOINT,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self._key},
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=300) as response:
                result = json.load(response)
        except HTTPError as exc:
            exc.close()
            raise RunError(f"GMS 요청이 거절됐습니다 (HTTP {exc.code}).", exc.code) from None
        except TimeoutError:
            raise RunError("GMS 응답 시간이 초과됐습니다.") from None
        except URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise RunError("GMS 응답 시간이 초과됐습니다.") from None
            raise RunError("GMS에 연결할 수 없습니다.") from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise RunError("GMS 응답이 올바른 JSON이 아닙니다.") from None

        if not isinstance(result, dict) or result.get("status") != "completed":
            raise RunError("GMS가 평가를 완료하지 못했습니다.")
        output = result.get("output")
        if not isinstance(output, list):
            raise RunError("GMS 응답의 출력 목록이 올바르지 않습니다.")
        content = []
        for message in output:
            if isinstance(message, dict) and message.get("type") == "message" and message.get("role") == "assistant":
                parts = message.get("content")
                if not isinstance(parts, list) or any(not isinstance(part, dict) for part in parts):
                    raise RunError("GMS 응답의 메시지 형식이 올바르지 않습니다.")
                content.extend(parts)
        if any(item.get("type") == "refusal" for item in content):
            raise RunError("GMS 모델이 평가 응답을 거부했습니다.")
        document = "\n".join(
            item["text"] for item in content
            if item.get("type") == "output_text" and isinstance(item.get("text"), str)
        ).strip()
        if not document:
            raise RunError("GMS 응답에 Markdown 본문이 없습니다.")
        return document


def file_id(value, name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", value or "") or re.fullmatch(
        r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", value, re.IGNORECASE
    ):
        raise RunError(f"{name}에는 영문자, 숫자, 하이픈, 밑줄로 된 안전한 ID를 사용하세요.")
    return value


def read_markdown(directory, path):
    if path.suffix.lower() != ".md":
        raise RunError("입력은 Markdown(.md)이어야 합니다.")
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(TEST_DIR) or not resolved.is_relative_to(directory.resolve()):
        raise RunError("허용된 입력 폴더 안에 있는 파일만 읽을 수 있습니다.")
    return resolved.read_text(encoding="utf-8-sig")


def optional_markdown(directory, path):
    try:
        return read_markdown(directory, path)
    except FileNotFoundError:
        return None


def repo_path(path):
    return path.relative_to(ROOT_DIR).as_posix()


@contextmanager
def output_directory(path):
    path.mkdir(parents=True, exist_ok=True)
    if path.resolve() == TEST_DIR or not path.resolve().is_relative_to(TEST_DIR):
        raise RunError("출력 폴더가 test 하위에 있어야 합니다.")
    marker = path / ".agent-running"
    try:
        with marker.open("x"):
            pass
    except FileExistsError:
        raise RunError("같은 출력 폴더에 실행 중인 작업이 있습니다.") from None
    try:
        yield
    finally:
        marker.unlink()


def write_markdown(path, document):
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        file.write(document.rstrip() + "\n")
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def batch_metadata(batch_id, as_of, variant):
    file_id(batch_id, "배치 ID")
    if variant not in {"D0", "D2"}:
        raise RunError("입력 변형은 D0 또는 D2여야 합니다.")
    if variant == "D2" and as_of != "T0":
        raise RunError("D2의 기준 시점은 T0여야 합니다.")
    if variant == "D0":
        try:
            date = datetime.fromisoformat((as_of or "").replace("Z", "+00:00"))
        except ValueError:
            date = None
        if date is None or date.utcoffset() is None:
            raise RunError("D0 기준 시점에 시간대가 포함된 ISO 8601 시각을 지정하세요.")
    return {"배치 ID": batch_id, "기준 시점": as_of, "입력 변형": variant}


def metadata_lines(fields):
    return "\n".join(f"- {key}: {value}" for key, value in fields.items())


def read_fields(block):
    return {key: value.strip() for key, value in re.findall(r"^- ([^:\n]+):[ \t]*([^\n]+)$", block, re.M)}


def section(document, heading):
    lines = document.splitlines()
    try:
        start = lines.index("## " + heading) + 1
    except ValueError:
        raise RunError("필수 섹션 누락: " + heading) from None
    end = next((i for i in range(start, len(lines)) if re.match(r"^#{1,2} ", lines[i])), len(lines))
    return "\n".join(lines[start:end])


def check_fields(fields, expected):
    for name, value in expected.items():
        if fields.get(name) != value:
            raise RunError("입출력 메타데이터 불일치: " + name)


def check_title(document, title):
    if not document.strip() or document.lstrip().splitlines()[0] != "# " + title:
        raise RunError("Markdown 문서 제목이 계약과 일치하지 않습니다.")


def table_row(*values):
    return "| " + " | ".join(values) + " |"


def small_output(batch_id, company_id):
    return SMALL_DIR / batch_id / (company_id + ".md")


def render_batch(metadata, entries):
    rows = [
        table_row(company, status, repo_path(small_output(metadata["배치 ID"], company)) if status == "COMPLETED" else "없음")
        for company, status in entries.items()
    ]
    return "\n".join([
        "# 배치 입력", "", metadata_lines(metadata), "", "## 평가 대상", "",
        table_row(*BATCH_HEADERS), table_row("---", "---", "---"), *rows,
    ])


def read_batch(document, batch_id):
    check_title(document, "배치 입력")
    fields = read_fields(document.split("\n## 평가 대상", 1)[0])
    metadata = batch_metadata(batch_id, fields.get("기준 시점"), fields.get("입력 변형"))
    check_fields(fields, metadata)
    lines = section(document, "평가 대상").strip().splitlines()
    if lines[:2] != [table_row(*BATCH_HEADERS), table_row("---", "---", "---")]:
        raise RunError("배치 목록의 평가 대상 표 형식이 올바르지 않습니다.")
    entries = {}
    seen = set()
    for line in lines[2:]:
        columns = line.strip().split("|")
        if len(columns) != 5 or columns[0] or columns[-1]:
            raise RunError("평가 대상 표에는 기업당 한 행을 적으세요.")
        company, status, path = (cell.strip() for cell in columns[1:-1])
        file_id(company, "기업 ID")
        if company.lower() in seen:
            raise RunError("배치 목록의 기업 ID가 중복됩니다.")
        if status not in EXECUTION_STATES:
            raise RunError("배치 목록의 실행 상태가 올바르지 않습니다.")
        expected = repo_path(small_output(batch_id, company)) if status == "COMPLETED" else "없음"
        if path != expected:
            raise RunError("배치 목록의 Small 평가 문서 경로가 올바르지 않습니다.")
        seen.add(company.lower())
        entries[company] = status
    if not entries:
        raise RunError("배치 목록에 평가 대상 기업이 없습니다.")
    return metadata, entries
