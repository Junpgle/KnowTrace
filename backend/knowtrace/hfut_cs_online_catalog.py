"""Allow-listed HFUT-CS-Online course catalog."""
REPOSITORY = "SaltGardenia/HFUT-CS-Online"
REPO_URL = f"https://github.com/{REPOSITORY}"
SITE_URL = "https://saltgardenia.github.io/HFUT-CS-Online/"
LICENSE = "Apache-2.0"
PROVIDER = "hfut-cs-online"

def _paths(folder, names):
    return [(f"src/content/{folder}/{name}.ts", None) for name in names]

# Only courses with structured chapter TOCs are listed. Attachment-only courses
# are intentionally excluded until the upstream project exposes structured text.
COURSES = {
 "operating-system":("操作系统","大三上","os",_paths("os",[*(f"ch{i}" for i in range(1,8)),"bonus"])),
 "computer-network":("计算机网络","大三上","net",[
  ("src/content/net/ch1.ts","第1章"),("src/content/net/ch2.ts","第2章"),
  ("src/content/net/ch3.ts","第3章"),("src/content/net/ch4.ts","第4章"),
  ("src/content/net/ch5-lan.ts","第5章"),("src/content/net/ch5.ts","第6章"),
  ("src/content/net/ch6.ts","第7章"),("src/content/net/ch7.ts","第8章")]),
 "computer-architecture":("计算机体系结构","大三上","ca",_paths("ca",[f"ch{i}" for i in range(1,15)])),
 "computer-organization":("计算机组成原理","大二下","co",_paths("courses/co",["ch1",*(f"ch{i}" for i in range(3,11))])),
 "compiler-principles":("编译原理","大二下","comp",_paths("courses/comp",[f"ch{i}" for i in range(1,8)])),
 "machine-learning":("机器学习","大二下","ml",_paths("courses/ml",[f"ch{i}" for i in range(1,6)])),
 "data-structures":("数据结构","大一下","ds",_paths("ds",[f"ch{i}" for i in range(1,9)])),
 "database-systems":("数据库系统","大三下","db",_paths("db",[f"ch{i}" for i in range(1,10)])),
 "software-engineering":("软件工程","大三下","se",_paths("se",[f"ch{i}" for i in range(1,14)])),
 "software-testing":("软件测试","大三下","st",_paths("st",[*(f"ch{i}" for i in range(1,8)),"ch9","ch10"])),
 "software-architecture":("软件体系结构","大三上","sa",_paths("sa",["ch4","ch5","ch7"])),
 "artificial-intelligence-economics":("人工智能经济学","大三下","aie",_paths("aie",[f"ch{i}" for i in range(1,9)])),
 "information-security-technology":("信息安全技术","大三下","sec",_paths("sec",["ch1","ch2","ch3","ch4","ch6","ch7"])),
 "big-data-processing":("大数据处理技术","大三下","bd",_paths("bd",["deck1"])),
 "computer-application-project-training":("计算机应用项目实训","大三下","cap",_paths("cap",["deck1"])),
 "advanced-mathematics":("高等数学","大一上","math",_paths("math",[f"ch{i}" for i in range(8,14)])),
 "program-design-fundamentals":("程序设计基础","大一上","pd",_paths("pd",[*(f"ch{i}" for i in range(1,10)),"ch11","ch12"])),
 "program-design-art":("程序设计艺术与方法","大二上","pat",_paths("pat",[f"deck{i}" for i in range(1,7)])),
 "university-physics":("大学物理","大二上","phys",_paths("phys",[f"deck{i}" for i in range(1,13)])),
 "probability-statistics":("概率论与数理统计","大二上","prob",_paths("prob",[f"deck{i}" for i in range(1,7)])),
 "linear-algebra":("线性代数","大一上","la",_paths("la",[f"ch{i}" for i in range(1,7)])),
 "assembly-language":("汇编语言程序设计","大二上","asm",_paths("asm",[f"deck{i}" for i in range(1,7)])),
 "python-programming":("Python程序设计","大二上","py",_paths("py",[f"deck{i}" for i in range(1,10)])),
 "embedded-systems":("嵌入式系统原理","大二下","emb",_paths("courses/emb",[f"ch{i}" for i in range(1,7)])),
 "combinatorics":("组合数学","大二下","comb",_paths("courses/comb",[f"ch{i}" for i in range(1,5)])),
 "computational-methods":("计算方法","大二上","cm",_paths("cm",[f"deck{i}" for i in range(7)])),
 "discrete-mathematics":("离散数学","大二上","dm",_paths("dm",[f"deck{i}" for i in range(1,7)])),
 "software-tools-environment":("软件工具与环境","大二下","ste",_paths("courses/ste",[f"ch{i}" for i in range(1,7)])),
 "natural-language-understanding":("自然语言理解","大三上","nlu",_paths("nlu",["deck1"])),
 "system-hardware-design":("系统硬件综合设计","大三上","hd",_paths("hd",[f"ch{i}" for i in range(1,5)])),
 "eda-training":("EDA实训","大二上","eda",_paths("eda",["deck1"])),
 "university-physics-lab":("大学物理实验","大二上","physlab",_paths("physlab",["deck1","deck2"])),
}

def list_source_courses():
    order={"大一上":1,"大一下":2,"大二上":3,"大二下":4,"大三上":5,"大三下":6,"大四上":7,"大四下":8}
    rows=[{"id":k,"name":v[0],"semester":v[1],"chapter_count":len(v[3]),
           "source_url":SITE_URL+v[2],"repository_url":REPO_URL,"license":LICENSE}
          for k,v in COURSES.items()]
    return sorted(rows,key=lambda x:(order.get(x["semester"],99),x["name"]))
