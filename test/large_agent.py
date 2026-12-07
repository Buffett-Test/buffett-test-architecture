"""Run the GMS Large Agent using only the selected Small evaluation files."""

import argparse
import re
import sys
from pathlib import Path

from gms import (
    DEFAULT_MODEL, LARGE_DIR, MANIFEST_NAME, SMALL_DIR, TEST_DIR, GMSClient, RunError,
    check_fields, check_title, file_id, output_directory, read_batch, read_fields, read_markdown,
    repo_path, section, small_output, write_markdown,
)

RESULT_STATES = {"SELECTED", "NO_CANDIDATES_AMONG_COMPARED", "NO_COMPARABLE", "INVALID_INPUT"}


def check_report(document, metadata):
    check_title(document, "배치 평가 결과 — " + metadata["배치 ID"])
    summary = read_fields(section(document, "배치 요약"))
    check_fields(summary, metadata)
    candidates = re.findall(r"^### ", section(document, "관찰 후보"), re.M)
    for heading in ("기업별 최종 판정", "비교하지 않은 기업", "선정 경계"):
        section(document, heading)
    state = summary.get("결과 상태")
    if state not in RESULT_STATES or len(candidates) > 3 or ((state == "SELECTED") != bool(candidates)):
        raise RunError("Large의 결과 상태 또는 후보 수가 올바르지 않습니다.")


def main():
    parser = argparse.ArgumentParser(description="한 배치의 Large Agent 평가를 SSAFY GMS로 실행합니다.")
    parser.add_argument("batch", help="Small 평가의 배치 ID 또는 test/SmallOutput 아래의 배치 폴더 경로")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="GMS 모델 ID")
    args = parser.parse_args()

    selection = Path(args.batch)
    if selection.name == args.batch:
        selection = SMALL_DIR / file_id(args.batch, "배치 ID")
    small_directory = selection.resolve()
    if small_directory.parent != SMALL_DIR.resolve() or not small_directory.is_dir():
        raise RunError("test/SmallOutput 아래에 있는 Small 평가 배치 폴더를 지정하세요.")
    batch_id = file_id(small_directory.name, "배치 ID")
    batch = read_markdown(small_directory, small_directory / MANIFEST_NAME)
    metadata, entries = read_batch(batch, batch_id)
    instructions = (TEST_DIR / "Large_Agent_프롬프트.md").read_text(encoding="utf-8-sig")
    destination = LARGE_DIR / (batch_id + ".md")

    with output_directory(LARGE_DIR):
        if destination.exists() or destination.is_symlink():
            raise RunError("이미 Large 결과가 있습니다. 재실험에는 새 배치 ID를 사용하세요.")
        documents = [batch.rstrip()]
        for company, status in entries.items():
            if status == "COMPLETED":
                path = small_output(batch_id, company)
                evaluation = read_markdown(small_directory, path)
                documents.append(f"### {repo_path(path)}\n\n{evaluation.rstrip()}")
        result = GMSClient(args.model).complete(instructions, "\n\n---\n\n".join(documents))
        check_report(result, metadata)
        write_markdown(destination, result)
        print("완료 " + repo_path(destination))


if __name__ == "__main__":
    try:
        main()
    except (RunError, OSError, UnicodeError) as error:
        sys.exit(str(error))
