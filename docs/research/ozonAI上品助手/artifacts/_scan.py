import re, os, json, collections, io, sys
root = r"E:\AI\项目\5ozon自动化软件\standalone\geekozon-erp\卖家国度-ozonAI上品助手V2.5.9"
out = r"E:\AI\项目\5ozon自动化软件\standalone\geekozon-erp\docs\research\ozonAI上品助手\artifacts"
files = []
for dp, dn, fn in os.walk(root):
    for f in fn:
        p = os.path.join(dp, f)
        if f.lower().endswith(('.js','.json','.html','.css')):
            files.append(p)
urls = collections.Counter()
paths = collections.Counter()
cjk = collections.Counter()
strlit = re.compile(r"""['"`]([^'"`\n]{2,120})['"`]""")
for p in files:
    try:
        s = open(p, encoding='utf-8', errors='ignore').read()
    except Exception as e:
        continue
    for m in re.finditer(r'https?://[^\s"\'`<>\\)]{4,200}', s):
        urls[m.group(0)] += 1
    for m in re.finditer(r'["\'`](/[a-zA-Z][a-zA-Z0-9_\-/{}.:$?=&%]{2,120})["\'`]', s):
        paths[m.group(1)] += 1
    for m in strlit.finditer(s):
        v = m.group(1)
        if re.search(r'[\u4e00-\u9fff]', v):
            cjk[v] += 1
with open(os.path.join(out,'urls.txt'),'w',encoding='utf-8') as f:
    for u,c in urls.most_common():
        f.write(f"{c}\t{u}\n")
with open(os.path.join(out,'paths.txt'),'w',encoding='utf-8') as f:
    for u,c in paths.most_common():
        f.write(f"{c}\t{u}\n")
with open(os.path.join(out,'cjk-strings.txt'),'w',encoding='utf-8') as f:
    for u,c in cjk.most_common():
        f.write(f"{c}\t{u}\n")
print("files", len(files), "urls", len(urls), "paths", len(paths), "cjk", len(cjk))
