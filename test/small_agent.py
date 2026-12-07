"""Generate and verify one Small Agent evaluation per company through GMS."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from gms import (
    DOCS_DIR, MANIFEST_NAME, SMALL_DIR, TEST_DIR, GMSClient, RunError,
    batch_metadata, check_fields, check_title, file_id, metadata_lines, optional_markdown,
    output_directory, read_batch, read_fields, read_markdown, render_batch, repo_path,
    section, small_output, write_markdown,
)

DEFAULT_SMALL_MODEL = "gpt-6-luna"
PRICE_GRADES = {"ATTRACTIVE", "MIXED", "UNATTRACTIVE", "UNASSESSABLE"}
COMPARISON_STATES = {"COMPARABLE", "DATA_INSUFFICIENT", "JUDGMENT_DEFERRED", "MINIMUM_CONDITION_FAILED"}
VERIFICATION_FAILURE = "검증 실패"
REQUEST_STOP_STATUSES = {401, 403, 404, 429}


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
    files = []
    docs = DOCS_DIR.resolve()
    for value in paths:
        path = Path(value).resolve()
        if not path.is_relative_to(docs) or not path.is_relative_to(TEST_DIR):
            raise RunError(f"test/docs 아래의 폴더나 파일을 지정하세요. ({value})")
        if path.is_dir():
            matches = sorted(
                file for file in path.rglob("*") if file.suffix.lower() == ".md" and file.is_file()
            )
            if not matches:
                raise RunError(f"폴더에 평가할 기업 Markdown 파일이 없습니다. ({value})")
            files.extend(matches)
        elif path.is_file() and path.suffix.lower() == ".md":
            files.append(path)
        else:
            raise RunError(f"폴더 또는 Markdown(.md) 파일을 찾을 수 없습니다. ({value})")

    sources = {}
    seen = set()
    for file in dict.fromkeys(path.resolve() for path in files):
        if not file.is_relative_to(docs) or not file.is_relative_to(TEST_DIR):
            raise RunError(f"test/docs 밖의 파일을 읽을 수 없습니다. ({file})")
        company = file_id(file.stem, "기업 파일명")
        if company.lower() in seen:
            raise RunError("회사 파일명에서 기업 ID가 중복됩니다.")
        seen.add(company.lower())
        sources[company] = file
    return sources


def main():
    parser = argparse.ArgumentParser(description="기업별 Small Agent 평가를 SSAFY GMS로 실행합니다.")
    parser.add_argument("--batch-id", help="저장에 사용할 배치 ID. 생략하면 자동으로 정합니다.")
    parser.add_argument("--as-of", default="T0", help="평가 기준 시점")
    parser.add_argument("--variant", choices=("D0", "D2"), default="D2", help="입력 변형")
    parser.add_argument("--model", default=DEFAULT_SMALL_MODEL, help="GMS 모델 ID. 기본값은 %(default)s입니다.")
    parser.add_argument("--all", action="store_true", help="test/docs의 모든 기업 Markdown을 읽습니다.")
    parser.add_argument("paths", nargs="*", metavar="경로", help="test/docs 아래의 폴더 또는 기업별 Markdown 경로")
    args = parser.parse_args()
    if args.all and args.paths:
        parser.error("--all과 폴더 또는 파일 경로를 함께 지정할 수 없습니다.")
    if not args.all and not args.paths:
        parser.error("평가할 폴더나 Markdown 파일 경로를 지정하세요. 전체를 평가하려면 --all을 사용하세요.")

    sources = {}
    for company, file in input_files([DOCS_DIR] if args.all else args.paths).items():
        source = read_markdown(DOCS_DIR, file)
        if not source.strip():
            raise RunError("기업 자료가 비어 있습니다: " + company)
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
        sources[company] = (file, source, digest)

    instructions = (TEST_DIR / "Small_Agent_프롬프트.md").read_text(encoding="utf-8-sig")
    batch_id = args.batch_id
    if batch_id is None:
        documents = sorted((repo_path(file), digest) for file, _, digest in sources.values())
        batch_inputs = (args.variant, args.as_of, args.model, instructions, documents)
        digest = hashlib.sha256(json.dumps(batch_inputs).encode("utf-8")).hexdigest()[:16]
        batch_id = f"{args.variant.lower()}-auto-{digest}"

    metadata = batch_metadata(batch_id, args.as_of, args.variant)
    directory = SMALL_DIR / batch_id

    with output_directory(directory):
        manifest = directory / MANIFEST_NAME
        previous = optional_markdown(directory, manifest)
        entries = dict.fromkeys(sources, "NOT_EVALUATED")
        if previous is not None:
            old_metadata, old_entries = read_batch(previous, batch_id)
            check_fields(old_metadata, metadata)
            if old_entries.keys() != entries.keys():
                raise RunError("기존 배치와 기업 목록이 다릅니다. 같은 목록 또는 새 배치 ID를 사용하세요.")
            entries.update(old_entries)

        pending = []
        for company, (file, source, digest) in sources.items():
            fields = {"기업 ID": company, "평가 ID": company, "스냅샷 ID": "S-" + digest[:16], **metadata}
            destination = small_output(batch_id, company)
            existing = optional_markdown(directory, destination)
            if existing is not None:
                check_evaluation(existing, company, fields)
                entries[company] = "COMPLETED"
                continue
            if entries[company] == "COMPLETED":
                entries[company] = "NOT_EVALUATED"
            pending.append((company, file, source, fields, destination))

        write_markdown(manifest, render_batch(metadata, entries))
        print(f"배치 {batch_id} · 모델 {args.model} · {repo_path(directory)}", flush=True)
        client = GMSClient(args.model) if pending else None
        for company, file, source, fields, destination in pending:
            path = repo_path(file)
            input_text = "\n".join([
                "# 기업 평가 입력", metadata_lines(fields), "", "## 필수조건", "", "없음", "",
                "## 원본 자료", "", f"- {path} — 본문 참조", "", f"### {path}", "", source,
            ])
            draft = None
            safe_to_keep_draft = True
            try:
                draft = client.complete(instructions, input_text)
                if draft == VERIFICATION_FAILURE:
                    safe_to_keep_draft = False
                    raise RunError("Small 초안을 안전하게 반환할 수 없습니다.")
                draft_block = f"# 검증 대상 Small 초안\n\n{draft}"
                review_input = f"# 검증 입력\n\n{input_text}\n\n{draft_block}"
                try:
                    result = client.complete(instructions, review_input)
                    if result == VERIFICATION_FAILURE:
                        safe_to_keep_draft = False
                        raise RunError("첫 검증에서 안전하게 저장할 수 있는 문서를 반환하지 못했습니다.")
                    check_evaluation(result, company, fields)
                except RunError as first_error:
                    if first_error.status in REQUEST_STOP_STATUSES:
                        raise
                    print(f"재검증 {company} — {first_error}", flush=True)
                    repair_input = "\n\n".join([
                        "# 검증 입력", f"## 이전 검증 실패 사유\n\n- {first_error}",
                        input_text, draft_block,
                    ])
                    result = client.complete(instructions, repair_input)
                    if result == VERIFICATION_FAILURE:
                        safe_to_keep_draft = False
                        raise RunError("재검증에서도 안전하게 저장할 수 있는 문서를 반환하지 못했습니다.")
                    check_evaluation(result, company, fields)
                write_markdown(destination, result)
                entries[company] = "COMPLETED"
                print(f"완료 {company}", flush=True)
            except (RunError, OSError) as exc:
                entries[company] = "FAILED"
                print(f"실패 {company} — {exc}", file=sys.stderr)
                if draft and safe_to_keep_draft:
                    draft_path = destination.with_suffix(".draft.md")
                    write_markdown(draft_path, draft)
                    print(f"  미검증 초안: {repo_path(draft_path)}", file=sys.stderr)
                failure_path = destination.with_suffix(".failure.md")
                write_markdown(failure_path, f"# Small 실패 — {company}\n\n- 사유: {exc}")
                if getattr(exc, "status", None) in REQUEST_STOP_STATUSES:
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
