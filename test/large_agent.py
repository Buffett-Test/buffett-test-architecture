"""Run the GMS Large Agent using only the selected Small evaluation files."""

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from gms import (
    BATCH_HEADERS, DEFAULT_MODEL, LARGE_DIR, MANIFEST_NAME, SMALL_DIR, BatchEntry, GMSClient, RunError,
    batch_metadata, metadata_lines,
    check_fields, file_id, load_instructions, output_directory, read_batch, read_fields, read_markdown,
    repo_path, section, small_output, table_row, write_markdown,
)


@dataclass(frozen=True)
class SmallBatch:
    directory: Path
    manifest: str
    metadata: dict[str, str]
    entries: dict[str, BatchEntry]


def load_batch(directory, manifest=None):
    batch_id = file_id(directory.name, "배치 ID", allow_hangul=True)
    if manifest is None:
        manifest = read_markdown(directory, directory / MANIFEST_NAME)
    metadata, entries = read_batch(manifest, batch_id)
    return SmallBatch(directory, manifest, metadata, entries)


def discover_batches():
    manifests = {}
    root = SMALL_DIR.resolve()
    if SMALL_DIR.is_dir():
        for directory in sorted(SMALL_DIR.iterdir()):
            path = directory / MANIFEST_NAME
            if directory.is_dir() and directory.resolve() == root / directory.name and path.is_file():
                manifests[directory.name] = (directory, read_markdown(directory, path))
    batches = []
    for name, (directory, manifest) in manifests.items():
        declared_id = read_fields(manifest.split("\n## 평가 대상", 1)[0]).get("배치 ID")
        if declared_id != name and declared_id in manifests and manifests[declared_id][1] == manifest:
            print(f"중복 배치 사본 제외: {name} → {declared_id}", file=sys.stderr)
            continue
        try:
            batches.append(load_batch(directory, manifest))
        except RunError as error:
            raise RunError(f"{name}: {error}") from error
    if not batches:
        raise RunError("test/SmallOutput에 읽을 수 있는 Small 배치 목록이 없습니다.")
    return batches


def evaluation_block(batch, company, entry, *, combined_id=None):
    path = small_output(batch.directory.name, entry.evaluation_id)
    try:
        evaluation = read_markdown(batch.directory, path)
        info = section(evaluation, "평가 정보")
        check_fields(read_fields(info), {
            "기업 ID": company, "평가 ID": entry.evaluation_id, "스냅샷 ID": entry.snapshot_id, **batch.metadata,
        })
        if combined_id is not None:
            # Relabel only the in-memory copy so the combined manifest can identify it.
            identifiers = {"배치 ID": combined_id, "평가 ID": company}
            combined_info = re.sub(
                r"(?m)^- (배치 ID|평가 ID):[^\n]*$",
                lambda match: f"- {match[1]}: {identifiers[match[1]]}",
                info,
            )
            heading = "\n## 평가 정보\n"
            provenance = f"\n- 원본 Small 배치 ID: {batch.directory.name}\n"
            evaluation = evaluation.replace(heading + info, heading + combined_info.rstrip() + provenance, 1)
        return f"### {repo_path(path)}\n\n{evaluation.rstrip()}"
    except (OSError, RunError, UnicodeError):
        return f"### {repo_path(path)}\n\n실행자 검증 결과: 문서를 연결하거나 읽을 수 없어 REVIEW_REQUIRED."


def evaluation_priority(batch, entry):
    if entry.status == "COMPLETED":
        path = small_output(batch.directory.name, entry.evaluation_id)
        if path.is_file():
            return (2, path.stat().st_mtime_ns)
        return (1, 0)
    return (0, (batch.directory / MANIFEST_NAME).stat().st_mtime_ns)


def combined_documents(batches, batch_id):
    first = batches[0].metadata
    scope = {key: value for key, value in first.items() if key != "배치 ID"}
    for batch in batches[1:]:
        try:
            check_fields(batch.metadata, scope)
        except RunError as error:
            raise RunError(f"같은 기준 시점·입력 변형·시점 모드의 배치만 종합할 수 있습니다: {batch.directory.name} ({error})") from error
    if len(batches) > 1 and scope["입력 변형"] == "D2" and scope["시점 모드"] == "STRICT":
        raise RunError("D2 엄격 모드의 여러 T0가 실제로 같은 시각인지 확인할 수 없습니다. 공통 스냅샷의 Small 전체 배치를 사용하세요.")

    selected = {}
    for batch in batches:
        for company, entry in batch.entries.items():
            key = company.casefold()
            previous = selected.get(key)
            if previous is not None:
                old_batch, _, old_entry = previous
                if entry.snapshot_id != old_entry.snapshot_id:
                    raise RunError(
                        f"{company}의 스냅샷이 두 배치에서 다릅니다: {old_batch.directory.name}, {batch.directory.name}"
                    )
                if evaluation_priority(batch, entry) <= evaluation_priority(old_batch, old_entry):
                    continue
            selected[key] = (batch, company, entry)

    metadata = batch_metadata(batch_id, first["기준 시점"], first["입력 변형"], first["시점 모드"])
    sources = ", ".join(batch.directory.name for batch in batches)
    rows = []
    evaluations = []
    for key in sorted(selected):
        batch, company, entry = selected[key]
        path = small_output(batch.directory.name, entry.evaluation_id)
        rows.append(table_row(
            company, company, entry.snapshot_id, entry.status,
            repo_path(path) if entry.status == "COMPLETED" else "없음",
        ))
        if entry.status == "COMPLETED":
            evaluations.append(evaluation_block(batch, company, entry, combined_id=batch_id))
    manifest = "\n".join([
        "# 배치 입력", "", metadata_lines(metadata), f"- 원본 Small 배치: {sources}", "", "## 평가 대상", "",
        table_row(*BATCH_HEADERS), table_row(*(["---"] * len(BATCH_HEADERS))), *rows,
    ])
    return [manifest, *evaluations], sources, len(rows)


def main():
    parser = argparse.ArgumentParser(description="Small 평가 문서를 SSAFY GMS Large Agent로 종합 평가합니다.")
    parser.add_argument("batch", nargs="?", help="Small 평가의 배치 ID 또는 test/SmallOutput 아래의 배치 폴더 경로")
    parser.add_argument("--all", action="store_true", help="SmallOutput의 배치를 합쳐 하나의 종합 평가를 실행합니다.")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="GMS 모델 ID")
    args = parser.parse_args()

    if bool(args.batch) == args.all:
        parser.error("배치 ID·폴더 경로 하나를 지정하거나 --all을 사용하세요.")
    if args.all:
        batches = discover_batches()
    else:
        selection = Path(args.batch)
        if selection.name == args.batch:
            selection = SMALL_DIR / file_id(args.batch, "배치 ID", allow_hangul=True)
        directory = selection.resolve()
        if directory.parent != SMALL_DIR.resolve() or not directory.is_dir():
            raise RunError("test/SmallOutput 아래에 있는 Small 평가 배치 폴더를 지정하세요.")
        batch = load_batch(directory)
    instructions = load_instructions("Large_Agent_프롬프트.md")

    with output_directory(LARGE_DIR):
        provenance = ""
        if args.all:
            label = "종합"
            destination = LARGE_DIR / f"large_output_{label}.md"
            suffix = 2
            while destination.exists() or destination.is_symlink():
                label = f"종합_{suffix}"
                destination = LARGE_DIR / f"large_output_{label}.md"
                suffix += 1
            batch_id = f"small_output_{label}"
            documents, sources, count = combined_documents(batches, batch_id)
            provenance = f"- 원본 Small 배치: {sources}\n"
            print(f"종합 평가: {len(batches)}개 배치, 기업 {count}곳 · {sources}", flush=True)
        else:
            batch_id = batch.directory.name
            report_label = batch_id.removeprefix("small_output_") or batch_id
            destination = LARGE_DIR / f"large_output_{report_label}.md"
            legacy_destination = LARGE_DIR / f"{batch_id}.md"
            if any(path.exists() or path.is_symlink() for path in (destination, legacy_destination)):
                raise RunError("이미 Large 결과가 있습니다. 재실험에는 새 배치 ID를 사용하세요.")
            documents = [batch.manifest.rstrip(), *(
                evaluation_block(batch, company, entry)
                for company, entry in batch.entries.items() if entry.status == "COMPLETED"
            )]
        result = GMSClient(args.model).complete(instructions, "\n\n---\n\n".join(documents))
        fingerprint = hashlib.sha256(instructions.encode("utf-8")).hexdigest()
        result = result.replace(
            "\n## 배치 요약\n",
            f"\n## 배치 요약\n\n- Large 모델: {args.model}\n- Large 프롬프트 지문: {fingerprint}\n{provenance}",
            1,
        )
        write_markdown(destination, result)
        print("완료 " + repo_path(destination))


if __name__ == "__main__":
    try:
        main()
    except (RunError, OSError, UnicodeError) as error:
        sys.exit(str(error))
