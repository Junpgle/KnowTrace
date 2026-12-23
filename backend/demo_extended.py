"""Synthetic, multi-week demonstration. Creates an isolated temporary database only."""
import argparse
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from fastapi.staticfiles import StaticFiles
import uvicorn

from demo_course import build, simulate, simulate_selection
from demo_materials import seed_materials, NETWORK, STRUCTURES
from knowtrace.db import transaction
from knowtrace.main import create_app

# Each triple gives one correct answer and two distractors.
CHOICES = [
    ("从右向左位权依次为 1、2、4、8", "从右向左位权均为 1", "位权由数字的大小决定"),
    ("n 位无符号整数最大为 2 的 n 次方减 1", "最大值为 2 的 n 次方", "最小值为负数"),
    ("按位异或在两位不同时得到 1", "按位与只需一个输入为 1", "异或相同位得到 1"),
    ("地址与掩码按位与得到网络地址", "前缀长度等于主机位数", "IPv4 地址长 64 位"),
    ("普通栈遵循后进先出", "栈从队尾加入并从队首取出", "栈必须连续存储"),
    ("普通队列遵循先进先出", "普通队列总从队尾取出", "队列与栈的访问顺序相同"),
    ("定长数组下标可用于计算元素偏移", "数组下标访问必须遍历所有前驱", "数组每个元素必须有后继指针"),
    ("普通单链表沿后继指针访问结点", "普通单链表可直接常数时间访问任意下标", "单链表不能插入结点"),
    ("二叉树每个结点最多有两个孩子", "二叉树每个结点必须有两个孩子", "二叉树的左右子树没有顺序"),
    ("双栈求值的运算符栈保存运算符", "运算符栈只保存数字", "减法归约时左右操作数可以交换"),
    ("不同关键字可能映射到同一散列地址", "散列函数必须保证不同关键字地址不同", "散列冲突说明关键字相同"),
    ("无向图每条边对两个端点的度各贡献 1", "无向图每条边只贡献一个度", "无向图度数之和等于边数"),
    ("广度优先遍历通常用队列", "广度优先遍历必须用栈", "广度优先先访问距离最远的顶点"),
    ("折半查找依赖有序序列", "折半查找适用于任意无序序列", "折半查找每次只排除一个元素"),
    ("归并操作合并两个有序序列", "归并前必须把序列全部打乱", "归并操作不比较元素"),
    ("二叉树前序遍历先访问根结点", "前序遍历先访问右子树", "中序遍历先访问根再访问左子树"),
]

# The second single-choice item tests application of the concept. The final
# option is a second specific true statement for the multiple-choice item.
APPLICATIONS = [
    ("二进制 10110 对应的十进制数是多少？", "22", "20", "26", "16 + 4 + 2 = 22", "二进制 1001 对应十进制 9"),
    ("7 位无符号整数最多能表示多大的数？", "127", "128", "255", "2 的 7 次方减 1 为 127", "6 位无符号整数共有 64 种编码"),
    ("二进制 1101 与 0110 按位异或得到什么？", "1011", "0100", "1111", "相同位为 0，不同位为 1，得到 1011", "同一个掩码连续异或两次可恢复原值"),
    ("192.0.2.77/26 的网络地址是什么？", "192.0.2.64", "192.0.2.0", "192.0.2.77", "末字节 77 与 192 按位与为 64", "/26 子网包含 64 个地址"),
    ("栈依次压入甲、乙、丙，再弹出一次，栈顶是什么？", "乙", "甲", "丙", "先弹出丙，乙成为栈顶", "栈可以用链表实现"),
    ("队列依次加入甲、乙、丙，再取出一次，队首是什么？", "乙", "甲", "丙", "甲先出队，乙成为队首", "普通队列在队尾入队"),
    ("数组首地址为 1000，每个元素 4 字节，下标从 0 起，元素 3 的地址是多少？", "1012", "1016", "1003", "1000 + 3 × 4 = 1012", "定长数组可由下标计算偏移"),
    ("单链表从第一个数据结点到第 5 个数据结点需沿后继指针移动几次？", "4 次", "5 次", "1 次", "第一个结点已在当前位置，向后移动 4 次", "普通单链表通常需逐结点查找"),
    ("二叉树根结点只有左孩子，左孩子又有一个右孩子，共有几个结点？", "3 个", "2 个", "4 个", "根、左孩子和左孩子的右孩子各计一个", "二叉树允许某一侧子树为空"),
    ("双栈求值时，表达式 8 - 2 × 3 的结果是多少？", "2", "18", "6", "先计算 2 × 3，再计算 8 - 6", "减法归约时应先弹出右操作数"),
    ("以除以 7 的余数作为地址，关键字 17 的散列地址是多少？", "3", "2", "7", "17 = 2 × 7 + 3", "关键字 10 和 17 可映射到同一地址"),
    ("无向简单图有 5 条边，所有顶点的度数之和是多少？", "10", "5", "25", "每条边对两个端点各贡献 1", "无向图的度数之和等于边数的两倍"),
    ("图中甲与乙、丙相邻，乙与丁相邻，从甲开始广度优先遍历，哪个顶点最后访问？", "丁", "乙", "丙", "先访问距离为 1 的乙、丙，再访问距离为 2 的丁", "广度优先遍历通常使用队列"),
    ("在有序数组 1、4、7、9、12 中折半查找 9，首次比较的元素是哪个？", "7", "4", "9", "五个元素的中间位置存放 7", "折半查找要求序列有序"),
    ("合并有序序列 2、6 和 1、5，合并结果是什么？", "1、2、5、6", "2、6、1、5", "1、5、2、6", "依次比较两个序列的首个未输出元素", "归并过程保持输出序列有序"),
    ("根为甲、左孩子为乙、右孩子为丙，前序遍历结果是什么？", "甲乙丙", "乙甲丙", "乙丙甲", "前序先根，再左子树，最后右子树", "中序遍历先左子树再根结点"),
]

# Each pair supplies a plausible fourth option for the conceptual and
# application single-choice items respectively. Neither is a correct answer.
SINGLE_DISTRACTORS = [
    ("从左向右位权依次为 1、2、4、8", "16"),
    ("n 位无符号整数最大为 2 的 n 次方加 1", "129"),
    ("按位异或在两位相同时得到 1", "0011"),
    ("地址与掩码按位或得到网络地址", "192.0.2.128"),
    ("普通栈只能从栈底删除元素", "栈为空"),
    ("普通队列从队首加入并从队尾取出", "队列为空"),
    ("数组访问任意下标都必须扫描全部元素", "1014"),
    ("普通单链表的每个结点都有前驱指针", "6 次"),
    ("二叉树每个结点最多有三个孩子", "5 个"),
    ("双栈求值的操作数栈只保存运算符", "24"),
    ("散列地址必然等于关键字本身", "4"),
    ("无向图中孤立顶点的度为 1", "15"),
    ("广度优先遍历总先访问距起点最远的顶点", "甲"),
    ("折半查找无需比较关键字", "12"),
    ("归并后序列长度等于较长序列的长度", "2、1、6、5"),
    ("二叉树前序遍历按根、右、左的顺序访问", "甲丙乙"),
]

def add_questions(db):
    with transaction(db) as c:
        k = 0
        for course, topics in (("demo", NETWORK), ("structures", STRUCTURES)):
            for group, name, idea, example, exercise in topics:
                point = c.execute("SELECT id FROM knowledge_points WHERE course_id=? AND canonical_name=?", (course,name)).fetchone()[0]
                source = c.execute("SELECT chunk_id FROM knowledge_point_sources WHERE knowledge_point_id=?", (point,)).fetchone()[0]
                correct, wrong1, wrong2 = CHOICES[k]
                stem2, right2, bad2a, bad2b, why2, extra = APPLICATIONS[k]
                concept_d, application_d = SINGLE_DISTRACTORS[k]
                records = [
                    ("single_choice", f"关于{name}，下列说法正确的是哪一项？", {"A":correct,"B":wrong1,"C":wrong2,"D":concept_d}, "A", correct),
                    ("single_choice", stem2, {"A":bad2a,"B":right2,"C":bad2b,"D":application_d}, "B", why2),
                    ("multiple_choice", f"关于{name}，选择所有正确的说法。", {"A":correct,"B":wrong1,"C":wrong2,"D":extra}, ["A","D"], f"{correct}。{extra}。"),
                    ("short_answer", f"请结合一个例子解释{name}的关键条件。", {}, correct, f"{correct}。{example}"),
                ]
                for j,(kind,stem,options,answer,explanation) in enumerate(records):
                    q = f"extended-{course}-{k}-{j}"
                    c.execute("INSERT INTO questions(id,course_id,origin) VALUES(?,?,'manual')",(q,course))
                    c.execute("""INSERT INTO question_versions(id,question_id,version_no,question_type,stem,options_json,
                        correct_answer_json,explanation,difficulty,review_status) VALUES(?,?,1,?,?,?,?,?,?,'approved')""",
                        (q,q,kind,stem,json.dumps(options,ensure_ascii=False),json.dumps(answer,ensure_ascii=False),explanation,2+j%2))
                    c.execute("INSERT INTO question_knowledge_points VALUES(?,?,1)",(q,point))
                    c.execute("INSERT INTO question_sources VALUES(?,?,NULL)",(q,source))
                    if kind != "short_answer":
                        c.execute("INSERT INTO question_skills VALUES(?,?)",(q, "application" if j<2 else "reasoning"))
                k += 1

def seed_learners(db):
    today=datetime.now(timezone.utc).date()
    with TestClient(create_app(db_path=db,storage_dir=db.parent/"uploads")) as client:
        for pi,name in enumerate(("模拟·循序学习","模拟·查漏补缺","模拟·进阶练习")):
            res=client.post("/api/profiles",json={"name":name}); res.raise_for_status()
            user=res.json()["id"]
            headers={"X-KnowTrace-Profile":user}
            for week in range(4):
                for day in range(2):
                    for course in ("demo","structures"):
                        # One session each day, with a range of question formats.
                        kind=("single_choice","true_false","multiple_choice")[(week+day+pi)%3]
                        count=6 if kind!="multiple_choice" else (4 if course=="demo" else 8)
                        r=client.post(f"/api/courses/{course}/quiz-sessions",headers=headers,json={
                            "count":count,"mode":"normal","question_types":[kind]})
                        r.raise_for_status()
                        session=r.json()
                        for n in range(count):
                            item=next(i for i in session["items"] if not i["answered"])
                            with transaction(db) as c:
                                row=c.execute("SELECT correct_answer_json FROM question_versions WHERE id=?",(item["question_version_id"],)).fetchone()
                                correct=json.loads(row[0])
                            wrong=(pi==0 and (n+day)%4==0) or (pi==1 and (n+week+day)%3==0) or (pi==2 and week==0 and n==0)
                            response=correct
                            if wrong:
                                if isinstance(correct,bool): response=not correct
                                elif isinstance(correct,list): response=["B"]
                                else: response="B" if correct!="B" else "A"
                            r=client.post("/api/quiz-items/"+item["quiz_item_id"]+"/answer",headers=headers,json={
                                "client_request_id":f"extended-{pi}-{week}-{day}-{course}-{n}",
                                "response":response,"elapsed_ms":(18+pi*4+week*2+n)*1000})
                            r.raise_for_status()
                            date=today-timedelta(days=27-week*7-day*3)
                            with transaction(db) as c:
                                c.execute("UPDATE answer_records SET answered_at=? WHERE id=?",
                                    (f"{date}T{10+pi:02d}:{0 if course=='demo' else 30:02d}:{n:02d}.000Z",r.json()["answer_id"]))
                            session=client.get("/api/quiz-sessions/"+session["id"],headers=headers).json()
            for course in ("demo","structures"):
                report=client.get(f"/api/courses/{course}/learning-report",headers=headers).json()
                print(name,course,report["answered"],report["correct"],flush=True)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8018)
    parser.add_argument("--web",type=Path,default=Path(__file__).resolve().parents[1]/"frontend/dist")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="knowtrace-rich-demo-") as tmp:
        db=build(Path(tmp)/"demo")
        simulate(db); simulate_selection(db); seed_materials(db)
        add_questions(db); seed_learners(db)
        app=create_app(db_path=db,storage_dir=db.parent/"uploads")
        app.mount("/",StaticFiles(directory=args.web,html=True),name="frontend")
        uvicorn.run(app,host="127.0.0.1",port=args.port)

if __name__=="__main__":
    main()
