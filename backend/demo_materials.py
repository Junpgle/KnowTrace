"""Short, original study sheets for the temporary demo courses only."""

import re

import fitz
from fastapi.testclient import TestClient
from knowtrace.db import transaction
from knowtrace.main import create_app

# Group, point, explanation, an independent worked example and a transfer task.
NETWORK = (
    (
        "数字表示",
        "二进制位权",
        "二进制从右向左的位权依次为 1、2、4、8。把值为 1 的各位所对应的位权相加。",
        "把 10011 分解成 10000、10 和 1，位权之和为 16 + 2 + 1，因此十进制值是 19。",
        "用四位二进制表示 9。若末尾增加一个 0，为什么每个非零位的位权都翻倍？",
    ),
    (
        "数字表示",
        "无符号整数",
        "n 位无符号整数有 2 的 n 次方种编码。最小值为 0，最大值比编码总数少 1。",
        "三位可以列出 000 到 111 共八种组合。111 对应 4 + 2 + 1，所以最大值为 7。",
        "给 32 个座位从 0 起连续编号。最少需要几位？若改为从 1 起编号，答案会怎样变化？",
    ),
    (
        "网络地址",
        "按位运算",
        "按位与要求同一位都为 1，按位或要求至少一位为 1，按位异或只在两位不同时得到 1。",
        "将 1011 和 0110 逐位对齐。按位与得到 0010，按位或得到 1111，按位异或得到 1101。",
        "若要只保留一个字节的低四位，应选择哪个掩码和哪种运算？请用两个不同的字节验证。",
    ),
    (
        "网络地址",
        "子网掩码",
        "IPv4 地址长 32 位。前缀长度给出网络位数。把地址与子网掩码按位与，即可得到网络地址。",
        "取 192.0.2.77/26。末字节的 77 是 01001101，掩码为 11000000，相与得到 01000000，即 64。网络地址为 192.0.2.64。",
        "把末字节分别改为 126、128，分别计算网络地址。哪一个仍在原子网内？",
    ),
)

STRUCTURES = (
    (
        "线性结构",
        "栈",
        "栈按后进先出的顺序访问，压入和弹出都发生在栈顶。数组和链表都可以实现这种顺序。",
        "压入甲、乙，弹出乙，再压入丙。从栈顶往下依次是丙、甲。用数组下标或链表指针标出栈顶，结果相同。",
        "画出每一步的栈顶。再解释为什么最近读到的未配对左括号应最先匹配。",
    ),
    (
        "线性结构",
        "队列",
        "普通队列从队尾加入，从队首取出，遵循先进先出。",
        "甲、乙依次入队。取出甲之后丙入队，此时队首仍是乙，队尾是丙。",
        "把相同的操作用于栈，第一次取出的元素会发生什么变化？",
    ),
    (
        "线性结构",
        "数组",
        "数组把相同大小的元素连续存放。从零开始的下标乘以元素大小给出相对首地址的偏移量。",
        "首地址为 1000，每个元素占 4 个字节。下标为 3 的元素起始地址为 1000 + 3 × 4，即 1012。",
        "若下标从 1 开始，写出第 i 个元素的地址计算式。",
    ),
    (
        "线性结构",
        "单链表",
        "普通单链表的每个结点保存指向后继的指针。查找指定位置通常需要沿指针逐个移动。",
        "从首个数据结点开始，访问第 4 个数据结点需要沿后继指针移动 3 次。",
        "已知前驱结点时，插入一个结点需要修改哪些指针？先后顺序有何影响？",
    ),
    (
        "树与图",
        "二叉树",
        "二叉树的每个结点最多有两个孩子。左、右子树有顺序，允许任一子树为空。",
        "根结点只有一个左孩子和只有一个右孩子的两棵树，结点总数相同，但结构不同。",
        "给三个结点画出两种高度不同的二叉树。",
    ),
    (
        "线性结构",
        "中缀表达式的双栈求值",
        "操作数栈保存数值，运算符栈保存尚待处理的符号。归约时注意先弹出右操作数。",
        "计算 8 减 2 乘 3 时，先把乘法归约成 6，再计算 8 减 6，结果为 2。",
        "为同一表达式添加括号改变优先级，写出每一步两个栈的内容。",
    ),
    (
        "查找与排序",
        "散列表",
        "散列函数把关键字映射为地址。不同关键字可能得到同一地址，需要处理冲突。",
        "用除以 7 的余数作为地址，关键字 10 和 17 都映射到 3，可用链表存放这两个关键字。",
        "再插入关键字 24 后，如何确认查到的记录与请求的关键字相同？",
    ),
    (
        "树与图",
        "图",
        "无向简单图的每条边都有两个不同的端点，对两个端点的度各贡献 1。",
        "三个顶点两两相连时，共有三条边。每个顶点度为 2，总和为 6。",
        "删除其中一条边，哪些顶点的度发生变化？度数总和减少多少？",
    ),
    (
        "树与图",
        "广度优先遍历",
        "广度优先遍历按离起点的边数逐层访问。用队列保存待处理顶点，入队时标记以避免重复。",
        "从甲出发，若乙和丙直接连到甲，丁仅连到乙，则乙和丙都应早于丁被访问。",
        "如果丁同时连到乙和丙，入队时标记能避免哪一种重复操作？",
    ),
    (
        "查找与排序",
        "折半查找",
        "有序序列允许利用中间元素的比较结果排除半个查找区间。无序序列不具备这一保证。",
        "在 1、4、7、9、12 中找 9。先比较中间的 7，再在右侧的 9 和 12 中继续查找。",
        "交换 1 和 12 后，举出一个会被错误排除的目标。",
    ),
    (
        "查找与排序",
        "归并排序",
        "归并操作反复比较两段有序序列中尚未输出的首元素，将较小者放入结果。",
        "合并 2、6 与 1、5 时，依次取出 1、2、5，最后追加剩下的 6。",
        "两个首元素相等时，先取哪一段中的元素可以保持排序的稳定性？",
    ),
    (
        "树与图",
        "树的遍历",
        "二叉树的前序、中序、后序遍历分别在两侧子树之前、之间、之后访问根结点。",
        "根为甲，左孩子为乙，右孩子为丙。三种次序分别是甲乙丙、乙甲丙、乙丙甲。",
        "为乙增加一个右孩子，再写出这棵树的三种遍历序列。",
    ),
)


def draw_text(page, y, text, size, color):
    """Keep Latin strings and digits proportional. Avoid splitting numbers."""
    x = 36
    for run in re.findall(r"[A-Za-z0-9./]+|.", text):
        font = "helv" if run.isascii() else "china-s"
        width = fitz.get_text_length(run, fontname=font, fontsize=size)
        if x + width > 548 and run not in "。，？、":
            x, y = 36, y + 22
        page.insert_text((x, y), run, fontname=font, fontsize=size, color=color)
        x += width
    return y


def sheet_pdf(title, topics):
    """Build an actual PDF and pass it through the normal course importer."""
    ink, accent = (0.09, 0.21, 0.30), (0.025, 0.41, 0.38)
    with fitz.open() as pdf:
        for index, (group, name, idea, example, prompt) in enumerate(topics, 1):
            page = pdf.new_page(width=600, height=490)
            page.draw_line((36, 30), (564, 30), color=accent, width=2)

            draw_text(page, 55, f"知迹     {title}    /    {group}", 12, accent)
            draw_text(page, 97, name, 24, ink)
            y = 132
            for label, body in (("关键条件", idea), ("例题拆解", example), ("独立练习", prompt)):
                draw_text(page, y, label, 13, accent)
                y = draw_text(page, y + 25, body, 15, ink) + 38
            if y > 463:
                raise ValueError("Study sheet is too long")
            page.draw_line((36, 439), (564, 439), color=(0.75, 0.82, 0.84), width=1)
            draw_text(page, 463, f"模拟演示课件    /    第 {index} 页", 11, accent)
        return pdf.tobytes(deflate=True)


def seed_materials(db):
    with TestClient(create_app(db_path=db, storage_dir=db.parent / "uploads")) as client:
        for course, title, topics in (
            ("demo", "计算机网络基础", NETWORK),
            ("structures", "数据结构", STRUCTURES),
        ):
            response = client.post(
                f"/api/courses/{course}/documents",
                files={
                    "file": (title + "复习讲义.pdf", sheet_pdf(title, topics), "application/pdf")
                },
            )
            response.raise_for_status()
            document = response.json()["id"]
            with transaction(db) as c:
                for i, group in enumerate(dict.fromkeys(t[0] for t in topics)):
                    c.execute(
                        "INSERT INTO chapters(id,course_id,title,ordinal) VALUES (?,?,?,?)",
                        (course + "-" + group, course, group, i),
                    )
                for page, (group, name, idea, *_) in enumerate(topics, 1):
                    point = c.execute(
                        "SELECT id FROM knowledge_points WHERE course_id=? AND canonical_name=?",
                        (course, name),
                    ).fetchone()[0]
                    chunk = c.execute(
                        "SELECT id,content_text FROM document_chunks WHERE document_id=? AND page_start=?",
                        (document, page),
                    ).fetchone()
                    if not chunk or name not in chunk[1].replace(" ", ""):
                        raise ValueError("Course page does not match its concept")
                    c.execute(
                        "UPDATE knowledge_points SET chapter_id=?,summary=? WHERE id=?",
                        (course + "-" + group, idea, point),
                    )
                    c.execute(
                        "INSERT INTO knowledge_point_sources VALUES(?,?,NULL)", (point, chunk[0])
                    )
                    c.execute(
                        """INSERT INTO question_sources
                            SELECT question_version_id,?,NULL FROM question_knowledge_points
                            WHERE knowledge_point_id=? AND is_primary=1""",
                        (chunk[0], point),
                    )
        with transaction(db) as c:
            for a, b, relation, note in (
                (0, 1, "compares", "比较后进先出与先进先出"),
                (2, 3, "compares", "按下标定位与沿指针遍历的区别"),
                (4, 11, "prerequisite_required", "先认识左右子树，再比较三种遍历"),
                (7, 8, "prerequisite_required", "遍历的对象是图的顶点和边"),
                (1, 8, "prerequisite_recommended", "队列用于保存下一层待访问顶点"),
                (2, 9, "prerequisite_recommended", "用数组下标定位中间元素"),
                (2, 10, "related", "用辅助数组合并有序段"),
                (2, 6, "related", "数组可用作散列表的存储结构"),
            ):
                c.execute(
                    """INSERT INTO knowledge_relations
                (id,source_kp_id,target_kp_id,relation_type,rationale,review_status)
                VALUES (?,?,?,?,?,'approved')""",
                    (f"ds-{a}-{b}", f"ds{a}", f"ds{b}", relation, note),
                )
