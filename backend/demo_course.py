"""Build a disposable, explicitly synthetic course. Never opens the user's DB."""
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from knowtrace.db import initialize, transaction

# Each example is a standalone, manually authored true/false proposition.
TOPICS = [
    ("二进制位权", [
        ("二进制 10 表示十进制 2。", True, "最低位权为 1，左侧依次为 2、4、8。"),
        ("二进制 101 表示十进制 6。", False, "4 + 0 + 1 = 5。"),
        ("十进制 13 的二进制表示为 1101。", True, "8 + 4 + 1 = 13。"),
        ("二进制 1011 与 0011 相加得到 1110。", True, "11 + 3 = 14。"),
        ("正整数的二进制末尾追加两个零，结果为原值的两倍。", False, "每左移一位乘 2，两位乘 4。"),
        ("七个不同状态至少需要 4 位定长二进制编码。", False, "3 位可编码 8 种状态。")]),
    ("无符号整数", [
        ("4 位无符号整数的最小值为 0。", True, "所有位都取 0。"),
        ("8 位无符号整数的最大值是 256。", False, "最大值为 2 的 8 次方减 1。"),
        ("十进制 64 可以用 6 位无符号整数表示。", False, "6 位的上限是 63。"),
        ("5 位无符号整数共有 32 种取值。", True, "每位有两种选择，共 2 的 5 次方。"),
        ("只保留低 8 位时，250 加 10 的结果为 4。", True, "260 对 256 取余为 4。"),
        ("无符号 8 位整数右移两位并高位补零，结果总是原数除以 4 的精确值。", False, "丢弃低位会向下取整。")]),
    ("按位运算", [
        ("两个二进制位均为 1 时，按位与的结果为 1。", True, "与要求两个操作数都为 1。"),
        ("任意无符号数与 0 按位或，结果为 0。", False, "按位或 0 保持每一位不变。"),
        ("二进制 1100 和 1010 按位与得到 1000。", True, "只有最高位同时为 1。"),
        ("二进制 0101 和 0011 按位异或得到 0111。", False, "相同位异或为 0，结果为 0110。"),
        ("对整数连续两次异或相同掩码可以还原原值。", True, "被翻转的位再翻转一次即复原。"),
        ("对任意正整数 x，x 与 x-1 按位与会消去最高的 1。", False, "消去的是最低的 1，例如 1010 与 1001 得 1000。")]),
    ("子网掩码", [
        ("IPv4 地址由 32 位组成。", True, "4 个八位组共 32 位。"),
        ("前缀 /24 表示有 24 位主机位。", False, "24 位网络前缀，余下 8 位为主机位。"),
        ("掩码 255.255.255.192 对应 /26。", True, "192 的二进制是 11000000。"),
        ("192.168.1.130/25 的网络地址为 192.168.1.0。", False, "130 与 128 按位与为 128。"),
        ("将一个 /24 网络等分为 8 个子网，需要 /27 前缀。", True, "借用 3 位可以划出 8 个子网。"),
        ("10.0.0.63 和 10.0.0.64 在同一个 /26 子网中。", False, "每个地址块有 64 个地址，二者跨越块边界。")]),
]


def build(folder: Path):
    folder.mkdir(exist_ok=False)
    db = folder / "knowtrace.sqlite3"
    initialize(db)
    with transaction(db) as c:
        c.execute("INSERT INTO users(id,username) VALUES('local','local')")
        c.execute("""INSERT INTO courses(id,owner_user_id,title)
                     VALUES('demo','local','模拟演示 · 计算机网络基础')""")
        for i, (name, examples) in enumerate(TOPICS):
            kp = f"kp{i}"
            c.execute("""INSERT INTO knowledge_points(id,course_id,canonical_name,review_status)
                         VALUES(?,'demo',?,'approved')""", (kp, name))
            if i:
                c.execute("""INSERT INTO knowledge_relations(id,source_kp_id,target_kp_id,
                    relation_type,review_status) VALUES(?,?,?,'prerequisite_required','approved')""",
                    (f"edge{i}", f"kp{i-1}", kp))
            for j, (stem, answer, explanation) in enumerate(examples):
                q = f"q{i}-{j}"
                c.execute("INSERT INTO questions(id,course_id,origin) VALUES(?,'demo','manual')", (q,))
                c.execute("""INSERT INTO question_versions(id,question_id,version_no,question_type,
                    stem,correct_answer_json,explanation,difficulty,review_status)
                    VALUES(?,?,1,'true_false',?,?,?,?,'approved')""",
                    (q, q, stem, json.dumps(answer), explanation, 1 + j // 2))
                labels = [
                    ("recall", "application", "application", "application", "reasoning", "reasoning"),
                    ("recall", "recall", "application", "application", "application", "reasoning"),
                    ("recall", "recall", "application", "application", "reasoning", "reasoning"),
                    ("recall", "recall", "application", "application", "reasoning", "reasoning"),
                ]
                c.execute("INSERT INTO question_skills VALUES(?,?)", (q, labels[i][j]))
                c.execute("INSERT INTO question_knowledge_points VALUES(?,?,1)", (q, kp))
    return db


def simulate(db):
    from fastapi.testclient import TestClient
    from knowtrace.main import create_app

    with TestClient(create_app(db_path=db, storage_dir=db.parent / "uploads")) as client:
        # Log predictions in exactly the same order as the final simulated
        # timestamps. Backdating one whole skill at a time would leak later days.
        today = datetime.now(timezone.utc).date()
        lengths = [5, 5, 3, 1]
        sessions = {}
        for j in range(max(lengths)):
            for i, n in enumerate(lengths):
                if j >= n:
                    continue
                if not j:
                    created = client.post("/api/courses/demo/quiz-sessions", json={
                        "count":n, "mode":"adaptive", "focus_id":f"kp{i}"})
                    created.raise_for_status()
                    sessions[i] = created.json()
                session = sessions[i]
                item = session["items"][-1]
                q = int(item["question_version_id"].split("-")[1])
                right = TOPICS[i][1][q][1]
                response = right if j < 5 - i * 2 else not right
                result = client.post("/api/quiz-items/" + item["quiz_item_id"] + "/answer", json={
                    "client_request_id":f"simulate-{i}-{j}", "response":response,
                    "elapsed_ms":(7 + i * 5 + j) * 1000})
                result.raise_for_status()
                # This is synthetic history in a freshly created demonstration DB.
                day = today - timedelta(days=3 - j // 2)
                with transaction(db) as c:
                    c.execute("UPDATE answer_records SET answered_at=? WHERE id=?",
                              (f"{day}T10:{j:02d}:{i:02d}.000Z", result.json()["answer_id"]))
                sessions[i] = client.get("/api/quiz-sessions/" + session["id"]).json()



# A second synthetic course exercises course isolation and the automatic switch.
# Each label has one diagnostic item except 栈, which has six for review practice.
STRUCTURES = [
    ("栈", "栈按后进先出的顺序访问元素。", True, "入栈和出栈都在栈顶进行。"),
    ("队列", "普通队列按后进先出的顺序取出元素。", False, "普通队列先进先出。"),
    ("数组", "已知首地址和定长元素大小，可以用下标直接定位数组元素。", True, "偏移量等于从零开始的下标乘以元素大小。"),
    ("单链表", "单链表支持按下标在常数时间内访问任意元素。", False, "没有额外索引时，需要从表头沿指针逐个访问。"),
    ("二叉树", "二叉树中每个结点至多有两个孩子。", True, "左右孩子可以分别为空。"),
    ("中缀表达式的双栈求值", "双栈求值中，运算符栈专门存放操作数。", False, "运算符栈保存运算符，操作数放在另一个栈中。"),
    ("散列表", "不同关键字可以得到相同的散列地址。", True, "两个关键字映射到同一地址称为冲突。"),
    ("图", "无向简单图的度数之和等于边数的两倍。", True, "每条边分别计入两个端点的度。"),
    ("广度优先遍历", "广度优先遍历通常用栈保存待访问的顶点。", False, "按层访问通常使用先进先出的队列。"),
    ("折半查找", "对任意无序数组都能直接用折半查找定位目标。", False, "依据中间元素排除一半区间需要有序性。"),
    ("归并排序", "归并排序会将有序子序列合并为更长的有序序列。", True, "合并阶段每次比较两段的未取出首元素。"),
    ("树的遍历", "二叉树的前序遍历先访问根结点。", True, "顺序为根、左子树、右子树。"),
    ("栈", "空栈连续压入 A、B 后，第一次弹出的是 A。", False, "B 最后入栈，位于栈顶。"),
    ("栈", "括号匹配可以用栈保存尚未匹配的左括号。", True, "右括号应当匹配最近的未匹配左括号。"),
    ("栈", "栈只能用数组实现。", False, "也可以用链表实现栈。"),
    ("栈", "空栈依次压入 1、2，弹出一次再压入 3，此时栈顶是 3。", True, "弹出的是 2，余下 1，随后 3 成为栈顶。"),
    ("栈", "栈的逻辑顺序要求元素在内存中连续存放。", False, "逻辑访问顺序与存储方式是两个问题。"),
]


def simulate_selection(db, *, legacy=False):
    from fastapi.testclient import TestClient
    from knowtrace.main import create_app

    with transaction(db) as c:
        c.execute("""INSERT INTO courses(id,owner_user_id,title,created_at)
            VALUES('structures','local','模拟演示 · 数据结构',
                   strftime('%Y-%m-%dT%H:%M:%fZ','now','-7 days'))""")
        for j, (name, stem, answer, explanation) in enumerate(STRUCTURES):
            kp = "ds0" if name == "栈" else f"ds{j}"
            q = f"ds-q{j:02d}"
            if j == 0 or name != "栈":
                c.execute("""INSERT INTO knowledge_points(id,course_id,canonical_name,review_status)
                    VALUES(?,'structures',?,'approved')""", (kp, name))
            c.execute("INSERT INTO questions(id,course_id,origin) VALUES(?,'structures','manual')", (q,))
            c.execute("""INSERT INTO question_versions(id,question_id,version_no,question_type,
                stem,correct_answer_json,explanation,difficulty,review_status)
                VALUES(?,?,1,'true_false',?,?,?,?,'approved')""",
                (q, q, stem, json.dumps(answer), explanation, 1 if j < 12 else 2))
            c.execute("INSERT INTO question_knowledge_points VALUES(?,?,1)", (q, kp))

        c.execute("""INSERT INTO knowledge_relations(id,source_kp_id,target_kp_id,
            relation_type,review_status) VALUES('ds-stack','ds0','ds5','prerequisite_required','approved')""")

    # The archived v1 appendix includes a final error. Leave the reversal for
    # the presenter in the live demo, so both decisions can be observed.
    today = datetime.now(timezone.utc).date()
    with TestClient(create_app(db_path=db, storage_dir=db.parent / "uploads")) as client:
        for j, (name, *_) in enumerate(STRUCTURES[:-1]):
            kp = "ds0" if name == "栈" else f"ds{j}"
            session = client.post("/api/courses/structures/quiz-sessions", json={
                "count": 1, "mode": "adaptive", "unanswered_only": True, "focus_id": kp})
            session.raise_for_status()
            item = session.json()["items"][0]
            right = STRUCTURES[int(item["question_version_id"].removeprefix("ds-q"))][2]
            result = client.post("/api/quiz-items/" + item["quiz_item_id"] + "/answer", json={
                "client_request_id": f"simulate-ds-{j}", "response": not right if legacy and j == 15 else right,
                "elapsed_ms": (9 + j) * 1000})
            result.raise_for_status()
            day = today - timedelta(days=3 - j // 6)
            with transaction(db) as c:
                c.execute("UPDATE answer_records SET answered_at=? WHERE id=?",
                          (f"{day}T11:{j:02d}:00.000Z", result.json()["answer_id"]))


if __name__ == "__main__":
    import argparse
    import uvicorn
    from demo_materials import seed_materials
    from fastapi.staticfiles import StaticFiles
    from knowtrace.main import create_app

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=8017, type=int)
    parser.add_argument("--web", type=Path, default=Path(__file__).resolve().parents[1]/"frontend/dist")
    args = parser.parse_args()
    if not (args.web / "index.html").is_file():
        parser.error("请先在 frontend 执行 npm run build")
    with tempfile.TemporaryDirectory(prefix="knowtrace-demo-") as tmp:
        folder = Path(tmp) / "demo"
        database = build(folder)
        simulate(database)
        simulate_selection(database)
        seed_materials(database)
        app = create_app(db_path=database, storage_dir=folder / "uploads")
        app.mount("/", StaticFiles(directory=args.web, html=True), name="frontend")
        print("模拟数据，仅用于流程演示。退出后本次演示记录将被清理。", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=args.port)
