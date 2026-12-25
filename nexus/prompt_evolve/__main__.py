"""通用 CLI：任意仓提供一个 target 工厂即可跑系统提示词自进化。

用法：
  python -m nexus.prompt_evolve --target pkg.mod:factory [--target ...] \
      --population 4 --generations 3 --out out/prompt_evolve

工厂返回 PromptTarget 或 dict[str, PromptTarget]（多目标一次跑）。
密钥走环境变量 PROMPT_EVOLVE_API_KEY / PROMPT_EVOLVE_MODEL / PROMPT_EVOLVE_BASE_URL。
"""
from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path

from .client import LlmClient
from .engine import evolve
from .models import PromptTarget


def _load(spec: str) -> dict[str, PromptTarget]:
    module_name, _, attr = spec.partition(":")
    factory = getattr(importlib.import_module(module_name), attr or "get_targets")
    produced = factory()
    if isinstance(produced, PromptTarget):
        return {produced.name: produced}
    if isinstance(produced, dict):
        return {str(k): v for k, v in produced.items() if isinstance(v, PromptTarget)}
    raise TypeError(f"target 工厂须返回 PromptTarget 或 dict[str, PromptTarget]，得到 {type(produced)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="通用系统提示词 LLM 在环自进化（nexus.prompt_evolve）")
    parser.add_argument("--target", action="append", required=True, help="工厂规格 module:factory（可多次）")
    parser.add_argument("--population", type=int, default=4)
    parser.add_argument("--generations", type=int, default=3)
    parser.add_argument("--seed", type=int, default=20261226)
    parser.add_argument("--out", default="out/prompt_evolve")
    args = parser.parse_args()
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    for spec in args.target:
        for name, target in _load(spec).items():
            client = LlmClient()
            try:
                summary = evolve(target, client, population=args.population,
                                 generations=args.generations, seed=args.seed,
                                 genepool_path=outdir / f"gene_pool_{name}.json")
            finally:
                client.close()
            safe = name.replace("/", "_").replace(":", "_")
            (outdir / f"winner_{safe}.json").write_text(
                json.dumps(summary["winner_slots"], ensure_ascii=False, indent=1), encoding="utf-8")
            (outdir / f"report_{safe}.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
            base, win = summary["baseline"], summary["winner"]
            print(f"[{name}] evals={summary['evals']} {base['tokens']}→{win['tokens']} tok"
                  f"（省 {summary['token_delta']}）一致性 {base['quality']}→{win['quality']}"
                  f" 覆盖{win['coverage']} 契约{win['contract_ok']} 可行{win['feasible']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["main"]
