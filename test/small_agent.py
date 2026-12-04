"""Run one independent GMS Small Agent request per company."""

import argparse
import hashlib
import sys
from pathlib import Path

from gms import (
    DEFAULT_MODEL, DOCS_DIR, MANIFEST_NAME, SMALL_DIR, TEST_DIR, GMSClient, RunError,
    batch_metadata, check_fields, check_title, file_id, metadata_lines, optional_markdown,
    output_directory, read_batch, read_fields, read_markdown, render_batch, repo_path,
    section, small_output, write_markdown,
)

PRICE_GRADES = {"ATTRACTIVE", "MIXED", "UNATTRACTIVE", "UNASSESSABLE"}
COMPARISON_STATES = {"COMPARABLE", "DATA_INSUFFICIENT", "JUDGMENT_DEFERRED", "MINIMUM_CONDITION_FAILED"}


def check_evaluation(document, company, fields):
    check_title(document, f"기업별 평가 — {company}")
    check_fields(read_fields(section(document, "평가 정보")), fields)
    grade = read_fields(section(document, "가치평가")).get("가격 매력")
    state = read_fields(section(document, "비교 가능 판정")).get("상태")
    for heading in ("공통 최소 지표표", "사업·재무와 투자 가설", "근거 목록"):
        section(document, heading)
    if grade not in PRICE_GRADES or state not in COMPARISON_STATES or (
        grade == "UNASSESSABLE" and state == "COMPARABLE"
    ):
        raise RunError("Small의 가격 매력 또는 비교 가능 상태가 올바르지 않습니다.")


def input_files(paths):
    files = [Path(path) for path in paths] if paths else sorted(DOCS_DIR.rglob("*.md"))
    if not files:
        raise RunError("test/docs 아래에 평가할 기업 Markdown을 넣으세요.")
    sources = {}
    seen = set()
    for path in files:
        file = path.resolve()
        company = file_id(file.stem, "기업 파일명")
        if company.lower() in seen:
            raise RunError("회사 파일명에서 기업 ID가 중복됩니다.")
        seen.add(company.lower())
        sources[company] = file
    return sources


def main():
    parser = argparse.ArgumentParser(description="기업별 Small Agent 평가를 SSAFY GMS로 실행합니다.")
    parser.add_argument("--batch-id", required=True, help="저장에 사용할 배치 ID")
    parser.add_argument("--as-of", default="T0", help="평가 기준 시점")
    parser.add_argument("--variant", choices=("D0", "D2"), default="D2", help="입력 변형")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="GMS 모델 ID")
    parser.add_argument("files", nargs="*", help="기업별 Markdown 경로. 생략하면 test/docs의 모든 Markdown을 읽습니다.")
    args = parser.parse_args()

    metadata = batch_metadata(args.batch_id, args.as_of, args.variant)
    sources = input_files(args.files)
    instructions = (TEST_DIR / "Small_Agent_프롬프트.md").read_text(encoding="utf-8-sig")
    directory = SMALL_DIR / args.batch_id

    with output_directory(directory):
        manifest = directory / MANIFEST_NAME
        previous = optional_markdown(directory, manifest)
        entries = dict.fromkeys(sources, "NOT_EVALUATED")
        if previous is not None:
            old_metadata, old_entries = read_batch(previous, args.batch_id)
            check_fields(old_metadata, metadata)
            if old_entries.keys() != entries.keys():
                raise RunError("기존 배치와 기업 목록이 다릅니다. 같은 목록 또는 새 배치 ID를 사용하세요.")
            entries.update(old_entries)

        pending = []
        for company, file in sources.items():
            source = read_markdown(DOCS_DIR, file)
            if not source.strip():
                raise RunError("기업 자료가 비어 있습니다: " + company)
            digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
            fields = {"기업 ID": company, "평가 ID": company, "스냅샷 ID": "S-" + digest, **metadata}
            destination = small_output(args.batch_id, company)
            existing = optional_markdown(directory, destination)
            if existing is not None:
                check_evaluation(existing, company, fields)
                entries[company] = "COMPLETED"
                continue
            if entries[company] == "COMPLETED":
                entries[company] = "NOT_EVALUATED"
            pending.append((company, file, source, fields, destination))

        write_markdown(manifest, render_batch(metadata, entries))
        client = GMSClient(args.model) if pending else None
        for company, file, source, fields, destination in pending:
            path = repo_path(file)
            input_text = "\n".join([
                "# 기업 평가 입력", metadata_lines(fields), "", "## 필수조건", "", "없음", "",
                "## 원본 자료", "", f"- {path} — 본문 참조", "", f"### {path}", "", source,
            ])
            try:
                result = client.complete(instructions, input_text)
                check_evaluation(result, company, fields)
                write_markdown(destination, result)
                entries[company] = "COMPLETED"
                print(f"완료 {company}", flush=True)
            except (RunError, OSError) as exc:
                entries[company] = "FAILED"
                print(f"실패 {company} — {exc}", file=sys.stderr)
                if getattr(exc, "status", None) in {401, 403, 404, 429}:
                    break
            finally:
                write_markdown(manifest, render_batch(metadata, entries))

        completed = sum(status == "COMPLETED" for status in entries.values())
        print(f"완료 {completed}/{len(entries)} · {repo_path(manifest)}")
        return 0 if completed == len(entries) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RunError, OSError, UnicodeError) as error:
        sys.exit(str(error))
