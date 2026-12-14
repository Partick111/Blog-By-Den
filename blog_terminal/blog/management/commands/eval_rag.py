# -*- coding: utf-8 -*-
"""RAG 命中判定评测集回归：输出 TP / FP / FN / TN 与错例

用法：
    python manage.py eval_rag                    # 使用默认评测集 blog_terminal/_eval/rag_queries.jsonl
    python manage.py eval_rag --file path.jsonl  # 自定义评测集
    python manage.py eval_rag --strict           # 存在误判 / 期望文章未命中时以非零退出码结束

评测集格式（JSONL，每行一条）：
    {"question": "...", "expect_slugs": ["slug-a"], "note": "..."}
    expect_slugs 为空数组表示期望拒答（知识库没有相关内容）。

说明：
- 正例判定 = 检索判命中（has_content=True）且返回结果包含任意 expect_slugs；
- TP/FP/FN/TN 按「是否命中」二分类统计（命中但文章不符单独计入错例）；
- 本命令真实调用嵌入模型与 Milvus（不 mock），每次调整阈值 / 命中规则后运行对比。
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from blog import ai_rag

DEFAULT_EVAL_FILE = Path(settings.BASE_DIR) / "_eval" / "rag_queries.jsonl"


def _load_cases(path: Path) -> list[dict]:
    cases: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for lineno, raw in enumerate(handle, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            try:
                data = json.loads(line)
            except ValueError as e:
                raise CommandError(f"第 {lineno} 行 JSON 解析失败：{e}") from e
            if not isinstance(data, dict):
                raise CommandError(f"第 {lineno} 行必须是 JSON 对象")
            question = str(data.get("question") or "").strip()
            if not question:
                raise CommandError(f"第 {lineno} 行缺少 question")
            expect = [
                str(s).strip()
                for s in (data.get("expect_slugs") or [])
                if str(s).strip()
            ]
            cases.append(
                {
                    "question": question,
                    "expect": expect,
                    "note": str(data.get("note") or ""),
                }
            )
    if not cases:
        raise CommandError("评测集为空")
    return cases


class Command(BaseCommand):
    help = "RAG 评测集回归：输出命中矩阵（TP/FP/FN/TN）与错例"

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            default=str(DEFAULT_EVAL_FILE),
            help="评测集 JSONL 路径（默认 blog_terminal/_eval/rag_queries.jsonl）",
        )
        parser.add_argument(
            "--strict",
            action="store_true",
            help="存在 FP / FN / 期望文章未命中时以非零退出码结束",
        )

    def handle(self, *args, **options):
        path = Path(options.get("file") or DEFAULT_EVAL_FILE)
        if not path.exists():
            raise CommandError(f"评测集不存在：{path}")
        cases = _load_cases(path)

        tp = fp = fn = tn = 0
        slug_miss = 0
        errors: list[str] = []
        rows: list[str] = []
        for case in cases:
            res = ai_rag.hybrid_search(case["question"])
            docs = res.get("docs") or []
            got_slugs: list[str] = []
            for doc in docs:
                slug = str(doc.get("slug") or "")
                if slug and slug not in got_slugs:
                    got_slugs.append(slug)
            predicted_hit = bool(res.get("has_content"))
            expected_hit = bool(case["expect"])
            detail = (
                f"sim={res.get('best_sim', 0.0)} "
                f"bm25={res.get('bm25_best', 0.0)} "
                f"cov={res.get('bm25_coverage', 0.0)} "
                f"docs={got_slugs}"
            )

            if expected_hit:
                slug_hit = any(slug in case["expect"] for slug in got_slugs)
                if not predicted_hit:
                    fn += 1
                    verdict = "漏召回"
                    errors.append(f"[漏召回] {case['question']} → {detail}")
                elif slug_hit:
                    tp += 1
                    verdict = "命中"
                else:
                    # 判命中但未包含期望文章：二分类仍算命中，单独计为错例
                    tp += 1
                    slug_miss += 1
                    verdict = "文章不符"
                    errors.append(f"[文章不符] {case['question']} → 期望 {case['expect']}，{detail}")
            else:
                if predicted_hit:
                    fp += 1
                    verdict = "误召回"
                    errors.append(f"[误召回] {case['question']} → {detail}")
                else:
                    tn += 1
                    verdict = "正确拒答"
            rows.append(
                f"{verdict}\t{case['question']}\t{detail}"
                + (f"\t（{case['note']}）" if case["note"] else "")
            )

        self.stdout.write(f"评测集：{path}（{len(cases)} 条）")
        for row in rows:
            self.stdout.write(row)
        self.stdout.write("")
        self.stdout.write(
            f"TP={tp} FP={fp} FN={fn} TN={tn} "
            f"（正例 {tp + fn} 条中的文章不符 {slug_miss} 条）"
        )
        self.stdout.write(f"错例 {len(errors)} 条：")
        for err in errors:
            self.stdout.write(f"  - {err}")
        if options.get("strict") and (fp or fn or slug_miss):
            raise CommandError(
                f"评测未通过：FP={fp} FN={fn} 文章不符={slug_miss}"
            )
