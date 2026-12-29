import os, json, hashlib, pathlib, urllib.request, subprocess
from playwright.sync_api import sync_playwright

url = os.environ.pop("WATCH_URL")

token = os.environ.pop("XTUIS_TOKEN", "").strip()
if not url.startswith("https://muse.ai/s/"):
    raise SystemExit("Configure WATCH_URL")
state = pathlib.Path("seen.txt")
seen = set(state.read_text().splitlines()) if state.exists() else set()

def scan():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("CHANNEL", "chrome"))
        page = browser.new_page()
        with page.expect_response(lambda r: r.url.endswith("/actions") and
                '"listDeals"' in (r.request.post_data or ""), timeout=60000) as event:
            page.goto(url, wait_until="domcontentloaded", timeout=50000)
        rows = event.value.json()["data"]["deals"]
        if not rows:
            raise ValueError("empty")
        return {hashlib.sha256((url + "/" + str(int(d["id"]))).encode()).hexdigest(): d
                for d in rows if d["title"]}

import base64, re, urllib.parse
from datetime import datetime, timedelta, timezone
from cryptography.fernet import Fernet

box = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("queue:" + url).encode()).digest()))
queue = pathlib.Path("pending.bin")

import html, xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
gh_token = os.environ.pop("SEARCH_TOKEN", "")
brand = re.compile(r"gpt|openai|codex|gemini|google|谷歌|antigravity|vertex ai|claude|克劳德|anthropic|sonnet|opus|chatgpt", re.I)
free = re.compile(r"免费|白嫖|公益|免单|(?<!\d)0[美元刀价]|[€$]0\b|试用|赠送|送.{0,8}(积分|额度|月|年|credit)|限免|免费档|free\b|free[-_]|giveaway|重置额度|额度翻倍", re.I)
proxy = re.compile(r"反代|逆向|2api|reverse.proxy|to.api|公益站|会员转|转api",re.I)
noise = re.compile(r"求助|求问|有没有|求推荐|请问|怎么|如何|求一个|收购|代充|代验|kyc|接码|封号|跑路|已失效|已过期|已结束|不可用|抽奖结束|富可敌国|高级推广|买一送一|代开|出售|求购|[?？]$",re.I)

def priority(d):
    title = re.sub(r"(谷歌|Google)(/GitHub)?\s*(登录|登陆|注册|sign.in)", "", d["title"],flags=re.I)
    if noise.search(title) or not brand.search(title):
        return False
    return bool(d.get("muse_hot") or free.search(title) or proxy.search(title) or
                d.get("deal_type") in ("truly_free","free_trial") or
                re.search(r"免费试用|免费领取|赠送|免费额度", str(d.get("value_text",""))))

def fetch(address, github=False):
    headers = {"User-Agent":"DealWatch/1.0"}
    if github and gh_token:
        headers["Authorization"] = "Bearer " + gh_token
    with urllib.request.urlopen(urllib.request.Request(address,headers=headers),timeout=14) as r:
        return r.read(8000000)

def linux(category):
    rss = ET.fromstring(fetch("https://linuxdorss.longpink.com/"+category+".xml"))
    items = rss.findall(".//item")
    if not items:
        raise ValueError()
    for item in items:
        title = item.findtext("title") or ""
        link = item.findtext("link") or ""
        if not re.fullmatch(r"https://linux\.do/t/(?:[^/]+/)?\d+/?",link):
            continue
        if datetime.now(timezone.utc)-parsedate_to_datetime(item.findtext("pubDate")) > timedelta(days=3):
            continue
        if priority(dict(title=title)):
            yield "ld:"+link.rstrip("/").split("/")[-1], dict(title=title,source_url=link,
                conditions="Linux.do 社区分享，资格与有效期请查看原帖。")

def github(query):
    params=urllib.parse.urlencode(dict(q=query+" archived:false fork:false stars:>=3",sort="updated",per_page=50))
    result=json.loads(fetch("https://api.github.com/search/repositories?"+params,True))
    for repo in result["items"]:
        name=repo["full_name"]
        desc=" ".join((repo.get("description") or "").split())[:160]
        if not re.fullmatch(r"[\w.-]+/[\w.-]+",name):
            continue
        title=name+" "+desc
        if (datetime.now(timezone.utc)-datetime.fromisoformat(repo["created_at"].replace("Z","+00:00"))).days>30:
            continue
        if priority(dict(title=title)):
            yield "gh:"+str(repo["id"]),dict(title=title,source_url="https://github.com/"+name,
                conditions="GitHub 开源项目，未审计。不要提交账号凭据。")

def extra(rows):
    initialized=set()
    for name,fn,arg in [
        ("Welfare",linux,"welfare"), ("Resources",linux,"resource"),
        ("GitHubProxy",github,"claude2api OR gemini2api OR codex2api OR chatgpt2api OR gpt2api"),
        ("GitHubFree",github,'free-gemini OR free-chatgpt OR free-claude OR free-codex in:name')]:
        try:
            found=dict(fn(arg))
        except Exception as exc:
            print(name,"unavailable",type(exc).__name__,getattr(exc,"code",0))
            continue
        print(name,"matches",len(found))
        marker=hashlib.sha256((url+"@"+name).encode()).hexdigest()
        for ident,d in found.items():
            key=hashlib.sha256((url+"/"+ident).encode()).hexdigest()
            rows[key]=d
            if marker not in seen:
                initialized.add(key)
        initialized.add(marker)
    changed=bool(initialized-seen)
    seen.update(initialized)
    return changed

def line(d):
    def clean(x):
        return re.sub(r"[\\*\[\]<>_`#|]", "", " ".join(str(x or "").split()))
    link = d.get("official_url") or d.get("source_url") or ""
    if not re.fullmatch(r"https://[^\s<>()]{1,500}", link):
        link = ""
    label = "" if link.startswith(("https://github.com/", "https://linux.do/")) else "情报中心 · "
    return "**" + label + clean(d["title"])[:120] + "**  \n" + clean(d.get("conditions") or d.get("description"))[:100] + "  \n" + link

def notify(title, body):
    if not re.fullmatch(r"[\w-]{8,180}", token):
        raise SystemExit("Invalid key format")
    host = "wx.xtuis.cn"
    args = dict(text=title, desp=body)
    try:
        req = urllib.request.Request(f"https://{host}/{token}.send", urllib.parse.urlencode(args).encode())
        with urllib.request.urlopen(req, timeout=25) as r:
            reply = json.load(r)
        ok = bool(re.search(r"wx_\d{14}_[A-Za-z0-9]+", json.dumps(reply)))
        if not ok:
            raise ValueError()
    except Exception:
        raise SystemExit("Notification not confirmed. Queue retained.") from None
    print("Notification accepted")

def save(data):
    queue.write_bytes(box.encrypt(json.dumps(data, ensure_ascii=False).encode()))
    state.write_text("".join(k + "\n" for k in sorted(seen)))
    if os.getenv("GITHUB_ACTIONS") == "true":
        for args in [["add", "seen.txt", "pending.bin"], ["commit", "-m", "Update notification checkpoint"], ["push"]]:
            subprocess.run(["git", *args], check=True)

def personal_feed():
    address, _, credential = os.environ["MUSE_FEED"].strip().partition("#")
    if not re.fullmatch(r"https://deal-muse-inbox-[a-z0-9]+\.[a-z0-9-]+\.workers\.dev/feed",address) or not re.fullmatch(r"[a-f0-9]{64}",credential):
        raise ValueError()
    request = urllib.request.Request(address, headers={"User-Agent":"DealWatch/1.0","Authorization":"Bearer "+credential})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args):
            return None
    opener=urllib.request.build_opener(NoRedirect())
    with opener.open(request,timeout=15) as response:
        data=json.loads(response.read(500000))
    history=data["history"]
    if not history:
        raise LookupError("waiting for first sync")
    stamp=datetime.strptime(history[0]["stamp"][:19], "%Y-%m-%d %H:%M:%S")
    now=datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
    print("Muse last starts", [datetime.strptime(h["stamp"][:19], "%Y-%m-%d %H:%M:%S").strftime("%H:%M:%S") for h in history[:5]])
    if abs((now-stamp).total_seconds())>1200:
        raise TimeoutError("stale")
    deals=[]
    for item in data["items"]:
        title=" ".join(item["title"].split())[:190]
        link=item["url"]
        if not title or not re.fullmatch(r"https://(?:github\.com|linux\.do|[\w.-]+\.google\.com|openai\.com|claude\.ai|www\.anthropic\.com)/[^\s<>()\\]{1,470}",link,re.I):
            continue
        if re.search(r"领完|售罄|已过期|已失效|疑似失效|已结束|已领光|已关闭|已下架|已抢光|expired|sold out",title,re.I):
            continue
        when=item.get("published_at_beijing","")[:19]
        if re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d",when):
            if (now-datetime.fromisoformat(when))>timedelta(days=3):
                continue
        else:
            when="发布时间待核实"
        hot=bool(re.search("重点|high|urgent|hot",item.get("priority",""),re.I))
        deals.append(dict(title=title,source_url=link,muse_hot=hot,conditions="Muse · "+when+" · 资格及有效期请核对原文"))
    return deals,stamp.isoformat(" ")

def merge_muse(rows):
    if not os.getenv("MUSE_FEED"):
        return False
    try:
        deals, stamp = personal_feed()
    except Exception as error:
        print("Personal feed unavailable",type(error).__name__)
        return False
    print("Personal feed",stamp,"valid entries",len(deals))
    marker = hashlib.sha256((url+"@personal-feed-v1").encode()).hexdigest()
    initialized = marker in seen
    before = len(seen)
    known = {canonical(d.get("official_url") or d.get("source_url") or "") for d in rows.values()}
    for d in deals:
        link = canonical(d["source_url"])
        ident = ("ld:"+link.split("/")[-1] if link.startswith("https://linux.do/t/") else "personal:"+link)
        key = hashlib.sha256((url+"/"+ident).encode()).hexdigest()
        if key in rows:
            continue
        if not initialized or link in known:
            seen.add(key)
        elif key not in seen:
            rows[key] = d
        known.add(link)
    seen.add(marker)
    return len(seen)!=before

def canonical(link):
    m=re.fullmatch(r"https://linux\.do/t/(?:[^/]+/)?(\d+)(?:/\d+)?/?",link.split("?")[0])
    if m:
        return "https://linux.do/t/"+m.group(1)
    if link.startswith("https://github.com/"):
        return link.split("?")[0].rstrip("/").lower()
    return link.split("#")[0].rstrip("/")

def muse_test():
    try:
        deals, stamp = personal_feed()
    except Exception as e:
        raise SystemExit("Personal feed failed: "+type(e).__name__) from None
    print("Personal feed test",stamp,"valid entries",len(deals))
    if not deals: raise SystemExit("No recent samples")
    sample = sorted(deals,key=priority,reverse=True)[:3]
    notify("【测试】Muse AI 优惠雷达", "最近抓取 "+stamp+"（北京时间）\n个人雷达本轮读取 "+str(len(deals))+" 条。以下为样例，非新增提醒。\n\n"+
           "\n\n".join(map(line,sample))+"\n\n仅供参考，勿向第三方提交账号凭据。")

def process(rows, now):
    if not seen:
        raise SystemExit("Missing baseline or page data")
    data = json.loads(box.decrypt(queue.read_bytes())) if queue.exists() else dict(items={},day="",used=0,last="")
    today = now.date().isoformat()
    due = (now.date() - timedelta(days=int(now.hour < 18))).isoformat()
    pending = data["items"]
    if data["day"] != today:
        data.update(day=today, used=0)
    changed = extra(rows)
    if os.getenv('MUSE_FEED'):
        changed |= merge_muse(rows)
    if not rows:
        print("No matching rows; checking backlog")
    fresh = rows.keys() - seen
    print("Visible:", len(rows), "New:", len(fresh), "Configured:", bool(token))
    for k in rows:
        if k in fresh:
            pending[k] = [priority(rows[k]), today if now.hour < 18 else (now.date()+timedelta(days=1)).isoformat(), line(rows[k])]
    if fresh or changed:
        seen.update(fresh)
        save(data)
    if not token:
        return
    limit = 300
    for instant in (True, False):
        if data["used"] >= limit - int(instant and data["last"] != today):
            continue
        keys = [k for k,(hot,day,_) in pending.items() if (hot if instant else day <= due and data["last"] < due)]
        if not keys:
            continue
        body = ""
        selected = []
        for k in keys:
            entry = pending[k][2] + "\n\n"
            if len((body+entry).encode()) > 30000:
                break
            body += entry
            selected.append(k)
        title = ("重点优惠 " if instant else "优惠晚报 ") + str(len(selected)) + " 条"
        if instant:
            title += " " + body.split("**")[1][:16]
        notify(title[:32], body+"活动以官方页面为准，请核对资格和续费条件。")
        for k in selected:
            del pending[k]
        data["used"] += 1
        if not instant:
            data["last"] = due
        save(data)

if __name__ == "__main__":
    if os.getenv("MUSE_TEST") == "true":
        muse_test()
        raise SystemExit(0)
    if os.getenv("TEST_ONLY") == "true":
        notify("【测试】羊毛雷达微信提醒", "重点优惠发现后立即提醒，普通优惠按北京时间每天 18 点汇总。")
        raise SystemExit(0)
    for attempt in range(2):
        try:
            rows = scan()
            break
        except Exception as exc:
            print("Read failed:", type(exc).__name__)
    else:
        print("Muse unavailable")
        rows = {}
    process(rows, datetime.now(timezone(timedelta(hours=8))))
