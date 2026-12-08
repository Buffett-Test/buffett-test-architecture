"""Generate and verify one Small Agent evaluation per company through GMS."""

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from dataclasses import replace
from pathlib import Path

from gms import (
    DOCS_DIR, MANIFEST_NAME, SMALL_DIR, TEST_DIR, BatchEntry, GMSClient, RunError,
    batch_metadata, check_fields, file_id, load_instructions, metadata_lines, optional_markdown,
    output_directory, read_batch, read_fields, read_markdown, render_batch, repo_path,
    small_output, table_records, table_row, write_markdown,
)

DEFAULT_SMALL_MODEL = "gpt-6-luna"
VERIFICATION_FAILURE = "검증 실패"
REQUEST_STOP_STATUSES = {401, 403, 404, 429}
CONDITION_HEADERS = ("조건 ID", "대상", "판정 기준", "필요 근거")


def read_conditions(path, companies):
    groups = {company: [] for company in companies}
    if path is None:
        return groups
    rows = table_records(Path(path).read_text(encoding="utf-8-sig"), CONDITION_HEADERS)
    seen = set()
    for condition_id, target, criterion, evidence in rows:
        file_id(condition_id, "조건 ID")
        if condition_id.lower() in seen or not criterion or not evidence:
            raise RunError("조건 ID가 중복되거나 판정 기준·근거가 빠졌습니다.")
        if target != "전체" and target not in groups:
            raise RunError("조건 대상이 배치 목록에 없습니다: " + target)
        seen.add(condition_id.lower())
        for company in groups if target == "전체" else (target,):
            groups[company].append((condition_id, target, criterion, evidence))
    return groups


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


def sector_batch_id(files, fingerprint, *, all_companies):
    sectors = {file.relative_to(DOCS_DIR).parts[0] if file.parent != DOCS_DIR else "미분류" for file in files}
    if all_companies:
        label = "전체"
    elif len(sectors) == 1:
        label = next(iter(sectors))
    else:
        label = "복수업종"
    label = unicodedata.normalize("NFC", label)
    slug = re.sub(r"[^A-Za-z0-9가-힣_-]+", "_", label)[:55].strip("_-") or "미분류"
    base = f"small_output_{slug}"

    # A suffixed directory may already hold this exact data and model configuration.
    for directory in sorted(SMALL_DIR.glob(base + "*")):
        if not re.fullmatch(re.escape(base) + r"(?:_[0-9]+)?", directory.name, re.IGNORECASE):
            continue
        if not directory.is_dir() or directory.resolve() != SMALL_DIR.resolve() / directory.name:
            continue
        try:
            manifest = optional_markdown(directory, directory / MANIFEST_NAME)
            if manifest and read_fields(manifest).get("Small 설정 지문") == fingerprint:
                return directory.name
        except (RunError, OSError, UnicodeError):
            continue

    candidate = base
    suffix = 2
    while (SMALL_DIR / candidate).exists() or (SMALL_DIR / candidate).is_symlink():
        candidate = f"{base}_{suffix}"
        suffix += 1
    return candidate


def main():
    parser = argparse.ArgumentParser(description="기업별 Small Agent 평가를 SSAFY GMS로 실행합니다.")
    parser.add_argument("--batch-id", help="저장에 사용할 배치 ID. 생략하면 small_output_섹터명 형식으로 정합니다.")
    parser.add_argument("--as-of", default="T0", help="평가 기준 시점")
    parser.add_argument("--variant", choices=("D0", "D2"), default="D2", help="입력 변형")
    parser.add_argument("--time-mode", choices=("STRICT", "FORMAT_ONLY"), help="기본값은 D0 STRICT, D2 FORMAT_ONLY")
    parser.add_argument("--conditions-file", help="승인된 필수조건을 담은 Markdown 표 파일")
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

    conditions = read_conditions(args.conditions_file, sources)
    instructions = load_instructions("Small_Agent_프롬프트.md")
    time_mode = args.time_mode or ("STRICT" if args.variant == "D0" else "FORMAT_ONLY")
    documents = sorted((repo_path(file), digest) for file, _, digest in sources.values())
    batch_inputs = (args.variant, args.as_of, time_mode, args.model, instructions, documents, sorted(conditions.items()))
    fingerprint = hashlib.sha256(json.dumps(batch_inputs).encode("utf-8")).hexdigest()[:16]
    batch_id = args.batch_id or sector_batch_id(
        (file for file, _, _ in sources.values()), fingerprint, all_companies=args.all,
    )
    metadata = batch_metadata(batch_id, args.as_of, args.variant, time_mode)
    directory = SMALL_DIR / batch_id

    with output_directory(directory):
        manifest = directory / MANIFEST_NAME
        previous = optional_markdown(directory, manifest)
        entries = {
            company: BatchEntry(company, "S-" + digest[:16])
            for company, (_, _, digest) in sources.items()
        }
        if previous is not None:
            old_metadata, old_entries = read_batch(previous, batch_id)
            check_fields(old_metadata, metadata)
            if read_fields(previous).get("Small 설정 지문") != fingerprint or {
                company: replace(entry, status="NOT_EVALUATED") for company, entry in old_entries.items()
            } != entries:
                raise RunError("기존 배치의 설정 또는 스냅샷이 다릅니다. 새 배치 ID를 사용하세요.")
            entries.update(old_entries)

        pending = []
        for company, (file, source, _) in sources.items():
            entry = entries[company]
            fields = {"기업 ID": company, "평가 ID": entry.evaluation_id, "스냅샷 ID": entry.snapshot_id, **metadata}
            destination = small_output(batch_id, entry.evaluation_id)
            existing = optional_markdown(directory, destination)
            if existing and existing.strip():
                entries[company] = replace(entry, status="COMPLETED")
                continue
            if entry.status == "COMPLETED":
                entries[company] = replace(entry, status="NOT_EVALUATED")
            pending.append((company, file, source, fields, destination))

        manifest_metadata = {**metadata, "Small 설정 지문": fingerprint, "Small 모델": args.model}
        write_markdown(manifest, render_batch(manifest_metadata, entries))
        print(f"배치 {batch_id} · 모델 {args.model} · {repo_path(directory)}", flush=True)
        client = GMSClient(args.model) if pending else None
        for company, file, source, fields, destination in pending:
            path = repo_path(file)
            condition_lines = ["없음"] if not conditions[company] else [
                table_row(*CONDITION_HEADERS), table_row("---", "---", "---", "---"),
                *(table_row(*row) for row in conditions[company]),
            ]
            input_text = "\n".join([
                "# 기업 평가 입력", metadata_lines(fields), "", "## 필수조건", "", *condition_lines, "",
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
                write_markdown(destination, result)
                entries[company] = replace(entries[company], status="COMPLETED")
                print(f"완료 {company}", flush=True)
            except (RunError, OSError) as exc:
                entries[company] = replace(entries[company], status="FAILED")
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
                write_markdown(manifest, render_batch(manifest_metadata, entries))

        completed = sum(entry.status == "COMPLETED" for entry in entries.values())
        print(f"완료 {completed}/{len(entries)} · {repo_path(manifest)}")
        return 0 if completed == len(entries) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RunError, OSError, UnicodeError) as error:
        sys.exit(str(error))
