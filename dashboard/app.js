"use strict";

const REGIONS = {de: "德国", nl: "荷兰", ch: "瑞士", at: "奥地利", no: "挪威", se: "瑞典", dk: "丹麦", fi: "芬兰", is: "冰岛", lu: "卢森堡", be: "比利时", fr: "法国",
  ie: "爱尔兰", es: "西班牙", it: "意大利", pt: "葡萄牙", uk: "英国", us: "美国", ca: "加拿大", ae: "阿联酋", qa: "卡塔尔", sa: "沙特阿拉伯",
  hk: "香港", sg: "新加坡", cn: "中国大陆", tw: "台湾", mo: "澳门", au: "澳大利亚"};
const PROGRAMME_REGIONS = ["us", "ca", "hk", "sg", "cn", "tw", "mo", "au", "ae", "qa", "sa"];
const STATUSES = {unreviewed: "未处理", pending: "待定", shortlisted: "感兴趣", preparing: "准备中", contacted: "已联系导师", applied: "已申请",
  interviewing: "面试", offer: "录取", unsuccessful: "未录取", rejected: "不考虑"};
const ENDED = ["offer", "unsuccessful", "rejected"];
const SENT = ["applied", "interviewing"];
const REASONS = {blocked: "网站禁止程序读取", "by department": "日期在各院系页面", "not found": "没找到统一的日期", "status only": "只写开放或关闭", "partly read": "只读到一部分",
  unreachable: "网站从本机打不开", "yearly notice": "每年发招生简章公布", "scholarship rounds": "按奖学金轮次公布", rolling: "全年可申请"};
const STEP = 100;
const SOON = 14;

const main = document.querySelector("#main"), side = document.querySelector("#detail"), message = document.querySelector("#message");
const filters = {jobs: {words: "", region: "", field: "", status: "unreviewed", near: true, fresh: false, dated: false}, programmes: {words: "", institution: "", region: "", near: true, dated: true}};
let data = {jobs: [], fields: [], keywords: [], today: ""}, open = null, unsaved = false, shown = STEP, request = 0, messageTimer;

/* Builds an element. Text always becomes a text node, so nothing from a website is run as code. */
function el(name, attributes = {}, ...children) {
  const node = document.createElement(name);
  for (const [key, value] of Object.entries(attributes)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && typeof value !== "string") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.flat().filter(child => child !== null && child !== undefined && child !== ""));
  return node;
}

function link(text, url) {
  return /^https?:\/\//.test(url) ? el("a", {href: url, target: "_blank", rel: "noopener noreferrer"}, text) : el("span", {}, text);
}

function say(text) {
  message.textContent = text;
  clearTimeout(messageTimer);
  messageTimer = setTimeout(() => { message.textContent = ""; }, 5000);
}

async function call(path, body) {
  let answer, result;
  try {
    answer = await fetch(path, body ? {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {});
    result = await answer.json();
  } catch {
    say("连不上仪表盘服务" + (body ? "，没有保存" : ""));
    throw new Error("no connection");
  }
  if (!answer.ok) {
    say(result.error);
    throw new Error(result.error);
  }
  return result;
}

function days(date) {
  return Math.round((Date.parse(date) - Date.parse(data.today)) / 86400000);
}

function dateCell(date, closed) {
  if (!date) return el("td", {class: "date quiet"}, closed ? "公告已关闭" : "未确认");
  const left = days(date);
  const note = left < 0 ? "已过" : left === 0 ? "今天" : `还有 ${left} 天`;
  return el("td", {class: "date"}, date, el("div", {class: "small " + (left >= 0 && left <= SOON ? "urgent" : "quiet")}, closed && left >= 0 ? "公告已关闭" : note));
}

function options(entries, chosen) {
  return entries.map(([value, text]) => el("option", {value, selected: value === chosen}, text));
}

function check(text, checked, change) {
  return el("label", {class: "check"}, el("input", {type: "checkbox", checked, onchange: event => change(event.target.checked)}), text);
}

function table(heads, rows) {
  return el("div", {class: "table"}, el("table", {}, el("thead", {}, el("tr", {}, heads.map(head => el("th", {}, head)))), el("tbody", {}, rows)));
}

function jobRow(job, last) {
  return el("tr", {"aria-selected": String(open === job.id), "data-id": job.id}, dateCell(job.deadline, job.closed),
    el("td", {class: "name"}, el("button", {class: "link", onclick: () => show(job.id)}, job.title), job.near && el("span", {class: "tag near"}, "方向相近") || "",
      job.new && el("span", {class: "tag"}, "新增") || "", job.programme && el("span", {class: "tag"}, "项目") || "",
      el("div", {class: "small quiet"}, [job.institution, job.location].filter(Boolean).join("，"))),
    el("td", {class: "region"}, REGIONS[job.region]), last);
}

/* Date by which something has to be done for an application. */
function due(job) {
  const dates = [job.next_date, SENT.includes(job.status) || ENDED.includes(job.status) ? "" : job.deadline].filter(Boolean);
  return dates.sort()[0] || "";
}

const active = () => data.jobs.filter(job => job.tracked && !ENDED.includes(job.status));

const views = {
  today() {
    const work = active().filter(job => due(job) && days(due(job)) <= SOON).sort((a, b) => due(a).localeCompare(due(b)));
    const fresh = data.jobs.filter(job => job.new && job.near && job.status === "unreviewed").sort((a, b) => (a.deadline || "9999").localeCompare(b.deadline || "9999"));
    const near = data.jobs.filter(job => job.near && job.status === "unreviewed" && job.deadline && days(job.deadline) <= SOON).sort((a, b) => a.deadline.localeCompare(b.deadline));
    main.append(el("h2", {}, `${data.today} 的待办`));
    main.append(el("h3", {}, `我的申请：${SOON} 天内要处理的`));
    main.append(work.length ? table(["截止", "名称", "地区", "下一步"], work.map(job => jobRow(job, el("td", {}, planText(job)))))
      : el("p", {class: "quiet"}, active().length ? "近两周没有要处理的。" : "还没有收藏。打开一个岗位，把状态改为“感兴趣”，它就会出现在这里。"));
    main.append(el("h3", {}, "近 7 天新增，方向相近"));
    main.append(fresh.length ? table(["截止", "名称", "地区", "学科"], fresh.map(job => jobRow(job, fieldCell(job)))) : el("p", {class: "quiet"}, "没有。"));
    main.append(el("h3", {}, `还没处理、${SOON} 天内截止，方向相近`));
    main.append(near.length ? table(["截止", "名称", "地区", "学科"], near.map(job => jobRow(job, fieldCell(job)))) : el("p", {class: "quiet"}, "没有。"));
  },

  jobs() {
    const chosen = filters.jobs, list = el("div");
    const update = (name, value) => { chosen[name] = value; shown = STEP; draw(); };
    const present = [...new Set(data.jobs.filter(job => !job.programme).map(job => job.region))];
    main.append(el("h2", {}, "找岗位"), el("div", {class: "filters"},
      el("input", {type: "search", placeholder: "标题、学校或城市", "aria-label": "搜索", value: chosen.words, oninput: event => update("words", event.target.value)}),
      el("select", {"aria-label": "国家", onchange: event => update("region", event.target.value)}, options([["", "全部国家"], ...Object.entries(REGIONS).filter(([code]) => present.includes(code))], chosen.region)),
      el("select", {"aria-label": "学科", onchange: event => update("field", event.target.value)}, options([["", "全部学科"], ...data.fields.map(name => [name, name]), ["-", "未能判断"]], chosen.field)),
      el("select", {"aria-label": "状态", onchange: event => update("status", event.target.value)}, options([["", "全部状态"], ...Object.entries(STATUSES)], chosen.status)),
      check("方向相近", chosen.near, value => update("near", value)), check("近 7 天新增", chosen.fresh, value => update("fresh", value)), check("有截止日", chosen.dated, value => update("dated", value))), list);
    function draw() {
      const words = chosen.words.toLocaleLowerCase().split(/\s+/).filter(Boolean);
      const found = data.jobs.filter(job => !job.programme && (!chosen.region || job.region === chosen.region) && (!chosen.status || job.status === chosen.status)
        && (!chosen.field || (chosen.field === "-" ? !job.fields.length : job.fields.includes(chosen.field))) && (!chosen.near || job.near) && (!chosen.fresh || job.new)
        && (!chosen.dated || job.deadline) && words.every(word => [job.title, job.institution, job.location].join(" ").toLocaleLowerCase().includes(word)))
        .sort((a, b) => (a.deadline || "9999").localeCompare(b.deadline || "9999"));
      list.replaceChildren(el("p", {class: "small quiet"}, `${found.length} 个，按截止日排序。学科由标题和正文自动判断，可能有误。`),
        found.length ? table(["截止", "名称", "国家", "学科"], found.slice(0, shown).map(job => jobRow(job, fieldCell(job)))) : el("p", {}, "没有符合条件的岗位。可以取消“方向相近”，或把状态改为“全部状态”。"),
        found.length > shown ? el("button", {class: "more", onclick: () => { shown += STEP; draw(); }}, "再显示 100 个") : "");
    }
    draw();
    main.append(keywordBox());
  },

  programmes() {
    const chosen = filters.programmes, list = el("div");
    let rows = [], timer;
    const update = (name, value) => { chosen[name] = value; clearTimeout(timer); timer = setTimeout(() => load(0), 250); };
    main.append(el("h2", {}, "找项目"), el("p", {class: "small quiet"}, "北美、中东和亚太多按项目招生。中国大陆和台湾的专业用中文搜索，台湾用繁体。"), el("div", {class: "filters"},
      el("input", {type: "search", placeholder: "专业", "aria-label": "专业", value: chosen.words, oninput: event => update("words", event.target.value)}),
      el("input", {type: "search", placeholder: "学校", "aria-label": "学校", value: chosen.institution, oninput: event => update("institution", event.target.value)}),
      el("select", {"aria-label": "地区", onchange: event => update("region", event.target.value)}, options([["", "全部地区"], ...PROGRAMME_REGIONS.map(code => [code, REGIONS[code]])], chosen.region)),
      check("方向相近", chosen.near, value => update("near", value)), check("只看已知未截止", chosen.dated, value => update("dated", value))), list);
    async function load(offset) {
      const query = new URLSearchParams({words: chosen.words, institution: chosen.institution, region: chosen.region, offset});
      if (chosen.near) query.set("near", "1");
      if (chosen.dated) query.set("dated", "1");
      const mine = ++request, result = await call("api/programmes?" + query);
      if (mine !== request) return;
      rows = offset ? rows.concat(result.rows) : result.rows;
      list.replaceChildren(el("p", {class: "small quiet"}, `${result.total} 个，按截止日排序。`),
        rows.length ? table(["截止", "专业", "地区", "我的状态"], rows.map(programmeRow)) : el("p", {}, "没有符合条件的项目。中国大陆、台湾、澳大利亚和阿联酋没有截止日，请取消“只看已知未截止”。"),
        rows.length < result.total ? el("button", {class: "more", onclick: () => load(rows.length)}, "再显示 100 个") : "");
    }
    load(0);
    main.append(keywordBox());
  },

  applications() {
    const mine = data.jobs.filter(job => job.tracked);
    main.append(el("h2", {}, "我的申请"));
    if (!mine.length) main.append(el("p", {class: "quiet"}, "还没有记录。在“找岗位”或“找项目”里打开一条，改状态或写备注后，它就会出现在这里。"));
    for (const status of ["interviewing", "preparing", "contacted", "shortlisted", "pending", "applied", "offer", "unreviewed", "unsuccessful"]) {
      const group = mine.filter(job => job.status === status).sort((a, b) => (due(a) || "9999").localeCompare(due(b) || "9999"));
      if (group.length) main.append(el("h3", {}, `${STATUSES[status]}（${group.length}）`), table(["截止", "名称", "地区", "下一步"], group.map(job => jobRow(job, el("td", {}, planText(job))))));
    }
    const dropped = mine.filter(job => job.status === "rejected");
    if (dropped.length) main.append(el("details", {}, el("summary", {}, `不考虑（${dropped.length}）`), table(["截止", "名称", "地区", "备注"], dropped.map(job => jobRow(job, el("td", {}, job.notes))))));
  },

  async sources() {
    main.append(el("h2", {}, "数据来源"));
    const place = el("div");
    main.append(place);
    const result = await call("api/sources");
    const rows = result.regions.map(item => el("tr", {}, el("td", {}, REGIONS[item.region]), el("td", {class: "date"}, item.time || "没有记录"), el("td", {}, String(item.sources)),
      el("td", {}, !item.time ? "" : !item.sources ? el("span", {class: "urgent"}, "没有结果，需要检查") : item.problems.length ? item.problems.map(source => el("div", {class: source.stale ? "urgent" : ""},
        `${source.name}：${source.outcome === "failed" ? "没有读到" : "只读到一部分"}${source.stale ? `，最后读到 ${source.last}` : ""}`)) : "都已读到")));
    place.append(el("h3", {}, "欧洲岗位，每天自动更新"), table(["国家", "最近更新", "来源数", "没读全的来源"], rows));
    place.append(el("h3", {}, "要自己查截止日的学校"), table(["地区", "学校", "原因", "入口"], result.checks.map(item => el("tr", {}, el("td", {}, REGIONS[item.region]), el("td", {class: "name"}, item.institution),
      el("td", {}, REASONS[item.reason] || item.reason), el("td", {}, link("打开", item.url))))));
  },
};

function planText(job) {
  return [job.next_date && el("div", {class: days(job.next_date) <= 3 ? "urgent" : ""}, job.next_date), job.next_step || (job.next_date ? "" : el("span", {class: "quiet"}, "未填"))];
}

function fieldCell(job) {
  return el("td", {class: "small field"}, job.fields.length ? job.fields.map(name => el("div", {}, name)) : el("span", {class: "quiet"}, "未能判断"));
}

/* Notes of the programme lists in Chinese, with pay per month in euros and yuan (ECB rates of 2026-12-24). */
const PER_EURO = {"HK$": 8.3825, "CAD ": 1.5362}, YUAN = 7.1433;
function explain(text) {
  return text.replace(/^(HK\$|CAD )([\d,]+) per (month|year)$/gm, (_, currency, amount, period) => {
    const euros = Number(amount.replaceAll(",", "")) / PER_EURO[currency] / (period === "year" ? 12 : 1), round = value => (Math.round(value / 10) * 10).toLocaleString("en");
    return `资助每月约 ${round(euros)} 欧元（${round(euros * YUAN)} 元人民币）`;
  }).replace(/^main round until (\S+); later applications only if places remain$/gm, "主轮 $1 截止，之后仅在有名额时考虑")
    .replace(/^scholarship applications until (\S+)$/gm, "奖学金 $1 截止").replace(/^(\d+) doctoral students$/gm, "在读博士生 $1 人");
}

function programmeRow(row) {
  const note = explain([row.funding, row.note].filter(Boolean).join("\n"));
  const manual = !row.deadline && row.check_url && el("div", {class: "small"}, link("去学校页面查", row.check_url), `（${REASONS[row.check_reason] || row.check_reason}）`);
  const date = dateCell(row.deadline);
  if (manual) date.append(manual);
  return el("tr", {"aria-selected": String(open === row.id), "data-id": row.id}, date, el("td", {class: "name"}, el("strong", {}, link(row.field, row.url)), el("div", {class: "small quiet"}, [row.institution, row.city].filter(Boolean).join("，")),
    note && el("div", {class: "small text"}, note) || ""), el("td", {class: "region"}, REGIONS[row.region]),
    el("td", {}, row.status ? el("button", {onclick: () => show(row.id)}, STATUSES[row.status]) : el("button", {onclick: () => track(row)}, "收藏")));
}

function keywordBox() {
  const input = el("textarea", {rows: 4, "aria-label": "方向关键词"});
  input.value = data.keywords.join("，");
  input.style.width = "100%";
  return el("details", {class: "more"}, el("summary", {}, "修改“方向相近”的关键词"), el("p", {class: "small quiet"}, "标题含有任意一个词就算方向相近。用逗号隔开，可以写任何语言。"), input,
    el("button", {class: "main more", onclick: async () => { await call("api/keywords", {keywords: input.value.split(/[,，;；\n]/)}); await refresh(); say("关键词已保存"); }}, "保存关键词"));
}

async function track(row) {
  await call("api/programme", {id: row.id});
  row.status = "shortlisted";
  await refresh();
  await show(row.id);
  say("已收藏，状态为“感兴趣”");
}

function mark() {
  for (const row of document.querySelectorAll("tr[data-id]")) row.setAttribute("aria-selected", String(row.dataset.id === open));
}

function leave() {
  return !unsaved || confirm("有内容还没保存，要放弃吗？");
}

function close() {
  open = null;
  unsaved = false;
  side.hidden = true;
  mark();
}

async function show(id) {
  if (open === id || !leave()) return;
  drawDetail(await call("api/job?id=" + encodeURIComponent(id)));
}

function drawDetail(job) {
  open = job.id;
  unsaved = false;
  const known = data.jobs.find(item => item.id === job.id);
  const status = el("select", {name: "status"}, options(Object.entries(STATUSES), job.status));
  const deadline = el("input", {type: "date", name: "deadline", value: job.deadline || ""});
  const step = el("input", {name: "next_step", value: job.next_step, placeholder: "例如：给导师写邮件", autocomplete: "off"});
  const date = el("input", {type: "date", name: "next_date", value: job.next_date});
  const notes = el("textarea", {name: "notes", placeholder: "备注：材料、导师、推荐人、联系情况", "aria-label": "备注"});
  notes.value = job.notes;
  const inputs = {status, deadline, next_step: step, next_date: date, notes}, before = Object.fromEntries(Object.entries(inputs).map(([name, input]) => [name, input.value]));
  const state = el("span", {class: "small quiet"});
  const changes = () => Object.fromEntries(Object.entries(inputs).filter(([name, input]) => input.value !== before[name]).map(([name, input]) => [name, input.value]));
  const form = el("form", {class: "plan",
    oninput: () => { unsaved = Object.keys(changes()).length > 0; state.textContent = unsaved ? "有修改，还没保存" : ""; },
    onsubmit: async event => {
      event.preventDefault();
      if (!Object.keys(changes()).length) return say("没有要保存的修改");
      const saved = await call("api/job", {id: job.id, ...changes()});
      unsaved = false;
      await refresh();
      drawDetail(saved);
      say("已保存");
    }},
    el("label", {for: "status"}, "状态"), status, el("label", {for: "deadline"}, "截止日"), deadline, el("label", {for: "next_step"}, "下一步"), step,
    el("label", {for: "next_date"}, "下一步日期"), date, notes, el("div", {class: "end"}, el("button", {class: "main"}, "保存"), state));
  for (const [name, input] of Object.entries(inputs)) input.id = name;
  const facts = [["入职", job.overview.start], ["期限", job.overview.duration], ["发布", job.overview.posted], ["企业合作线索", job.overview.industry_signal]].filter(([, value]) => value);
  side.replaceChildren(el("div", {class: "top"}, el("h2", {}, job.title), el("button", {onclick: () => leave() && close()}, "关闭")),
    el("p", {class: "quiet"}, [job.institution, job.location, known && REGIONS[known.region]].filter(Boolean).join("，")),
    known && known.closed ? el("p", {class: "urgent"}, "公告已关闭或已过截止日。你的记录会保留。") : "",
    el("p", {}, link("打开官方页面", job.url)), ...job.links.map(url => el("p", {class: "small"}, link("其他来源：" + new URL(url).hostname, url))),
    form, facts.length ? el("ul", {class: "plain"}, facts.map(([name, value]) => el("li", {}, el("span", {class: "quiet"}, name + "："), value))) : "",
    job.reason ? el("p", {}, "匹配理由：" + job.reason) : "", job.research_notes ? el("p", {class: "text"}, job.research_notes) : "",
    job.description ? el("h3", {}, known && known.programme ? "项目说明" : "公告正文") : "", job.description ? el("div", {class: "text"}, known && known.programme ? explain(job.description) : job.description) : el("p", {class: "quiet"}, "没有正文，请打开官方页面查看。"),
    job.timeline.length ? el("h3", {}, "修改记录") : "", el("ul", {class: "plain small"}, job.timeline.slice().reverse().map(item => el("li", {}, el("span", {class: "quiet"}, item.timestamp.slice(0, 10) + " "), history(item.note)))));
  side.hidden = false;
  side.scrollTop = 0;
  mark();
}

function history(note) {
  const found = note.match(/^(status|deadline): (\S+) -> (\S+)$/);
  if (!found) return note;
  const name = value => value === "-" ? "空" : STATUSES[value] || value;
  return `${found[1] === "status" ? "状态" : "截止日"}：${name(found[2])} → ${name(found[3])}`;
}

async function refresh() {
  data = await call("api/jobs");
  const top = main.scrollTop;
  draw();
  main.scrollTop = top;
}

function draw() {
  const name = views[location.hash.slice(1)] ? location.hash.slice(1) : "today";
  for (const item of document.querySelectorAll("nav a")) item.hash === "#" + name ? item.setAttribute("aria-current", "page") : item.removeAttribute("aria-current");
  main.replaceChildren();
  views[name]();
}

addEventListener("hashchange", () => { shown = STEP; draw(); main.scrollTop = 0; });
addEventListener("beforeunload", event => { if (unsaved) event.preventDefault(); });
addEventListener("keydown", event => { if (event.key === "Escape" && open && leave()) close(); });
/* A page left open overnight shows the new day when the user returns to it. */
addEventListener("focus", () => { if (data.today && data.today !== new Date().toLocaleDateString("sv") && !unsaved) refresh(); });
main.append(el("p", {class: "quiet"}, "正在读取岗位……"));
refresh();
