"""校验 JSON 路线；可选绑定真实卡库并预览一份问题的参考资料，不调用模型。"""
from pathlib import Path
import argparse
import json
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from duel.brain_bridge import parse_question
from duel.cards import CardDatabase, CardDatabaseError
from duel.combo_knowledge import load_knowledge, read_document, validate_document
from duel.combo_routes import ComboRouteEngine
from duel.board_state import parse_board_state


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT / "knowledge")
    parser.add_argument("--card-db", type=Path)
    parser.add_argument("--question", type=Path)
    args = parser.parse_args()
    if args.question and not args.card_db:
        parser.error("预览问题必须同时指定 --card-db")
    paths = sorted(args.directory.glob("*.json"))
    if not paths or len(paths) > 32:
        parser.error("知识目录为空或超过 32 份文件")
    identifiers, count = set(), 0
    try:
        for path in paths:
            document = read_document(path)
            validate_document(document)
            for recipe in document["recipes"]:
                key = document["id"] + "/" + recipe["id"]
                if key in identifiers:
                    raise ValueError("跨文件路线标识重复：" + key)
                identifiers.add(key)
                count += 1
        print(f"PASS 结构与引用：{len(paths)} 份文件，{count} 条路线")
        if args.card_db:
            with CardDatabase(args.card_db) as database:
                book = load_knowledge(args.directory, database)
                if book is None or len(book.recipes) != count:
                    raise ValueError("卡库、卡文或启用状态不匹配：没有完整加载所有路线")
                print(f"PASS 卡库及卡文绑定：{len(book.recipes)} 条路线；版本 {book.revision[:12]}")
                if args.question:
                    question = parse_question(args.question.read_text(encoding="utf-8"))
                    if question is None:
                        raise ValueError("问题文件缺少有效 id 或 kind")
                    context, selected = book.render(question)
                    print(json.dumps({"recipe_ids": selected, "context_chars": len(context)}, ensure_ascii=False))
                    print(context or "没有匹配路线，保留原决策提示")
                    if any(recipe.plan for recipe in book.recipes):
                        try:
                            state = parse_board_state(question.get("state", ""))
                        except (ValueError, TypeError, KeyError):
                            state = None
                        engine = ComboRouteEngine(book)
                        print("单题路线预览（尚未重放历史，不证明整条路线可完成）：")
                        print(engine.render(question, state))
        else:
            print("未指定卡库：尚未验证运行期绑定，也不代表对局测试通过")
    except (OSError, UnicodeError, ValueError, CardDatabaseError) as exc:
        print("FAIL " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
