import { mountGame } from "/game/app.js";

const textLimit = 8192;
const encoder = new TextEncoder();
const decoder = new TextDecoder();
const views = [...document.querySelectorAll("body > main > section")];
const navLinks = [...document.querySelectorAll(".top nav a[href^='#']")];

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function showView() {
  if (location.hash === "#similar") history.replaceState(null, "", "#search");
  const id = views.some(view => "#" + view.id === location.hash) ? location.hash.slice(1) : "search";
  for (const view of views) view.hidden = view.id !== id;
  for (const link of navLinks) {
    if (link.hash === "#" + id) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
}

function status(node, message, error = false) {
  node.textContent = message;
  node.dataset.error = String(error);
}

function updateBytes(field) {
  const bytes = encoder.encode(field.value).length;
  const count = field.form.querySelector(".bytes");
  if (count) {
    count.textContent = bytes ? bytes.toLocaleString("ko-KR") + " / 8,192 B" : "";
    count.classList.toggle("over-limit", bytes > textLimit);
  }
  field.setCustomValidity(bytes > textLimit ? "UTF-8 기준 8,192바이트까지 입력할 수 있습니다." : "");
}

async function request(path, data, signal) {
  const response = await fetch("/api/" + path, {
    method: "POST",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "서버에서 요청을 처리할 수 없습니다.");
  return result;
}

function errorDetail(error) {
  return error instanceof TypeError || error instanceof SyntaxError
    ? "로컬 서버에 연결할 수 없습니다."
    : error.message;
}

function failure(node, error) {
  status(node, errorDetail(error), true);
}

function submit(view, load, busyMessage, onStart, onResult) {
  const form = view.querySelector("form");
  const button = form.querySelector("button[type='submit']");
  const feedback = view.querySelector(".surface .status");
  const fields = [...form.querySelectorAll("input, textarea")];
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (button.disabled) return;
    const data = Object.fromEntries(new FormData(form));
    if (Object.values(data).some(value => !value.trim())) {
      status(view.querySelector(".home-status") || feedback, "검색할 내용을 입력해 주세요.", true);
      return;
    }
    button.disabled = true;
    for (const field of fields) field.readOnly = true;
    form.setAttribute("aria-busy", "true");
    onStart();
    status(feedback, busyMessage);
    try {
      const result = await load(data);
      status(feedback, onResult(result, data) || "");
    } catch (error) {
      failure(feedback, error);
    } finally {
      form.removeAttribute("aria-busy");
      button.disabled = false;
      for (const field of fields) field.readOnly = false;
    }
  });
}

const rank = index => String(index + 1).padStart(2, "0");
const score = value => value.toFixed(3);

async function loadDictionary({ text }) {
  const [reverse, similar] = await Promise.allSettled([
    request("search", { text }),
    request("similar", { word: text.trim() }),
  ]);
  if (reverse.status === "rejected" && similar.status === "rejected") throw reverse.reason;
  return { reverse, similar };
}

const search = document.querySelector("#search");
const searchCards = search.querySelector(".search-results");
const related = search.querySelector(".related-words");
const relatedCards = related.querySelector(".similar-results");
const dictionaryWarning = search.querySelector(".dictionary-warning");
const reverseTitle = search.querySelector(".reverse-title");
const searchTitle = search.querySelector("h1");

submit(search, loadDictionary, "우리말을 찾고 있습니다…", () => {
  search.classList.remove("search-home");
  search.classList.add("search-reported");
  search.querySelector(".surface").hidden = false;
  status(search.querySelector(".home-status"), "");
  dictionaryWarning.textContent = "";
  searchTitle.textContent = "검색 결과";
  related.hidden = true;
  reverseTitle.hidden = true;
  relatedCards.replaceChildren();
  searchCards.replaceChildren();
}, ({ reverse, similar }) => {
  const definitions = reverse.value?.results ?? [];
  const neighbors = similar.value?.results ?? [];
  if (reverse.status === "rejected") {
    dictionaryWarning.textContent = "설명 검색에 실패했습니다. " + errorDetail(reverse.reason);
  }
  if (similar.status === "rejected") {
    dictionaryWarning.textContent = "비슷한 말을 찾는 중 오류가 발생했습니다. " + errorDetail(similar.reason);
  }
  if (neighbors.length) {
    related.hidden = false;
    reverseTitle.hidden = !definitions.length;
    for (const item of neighbors) {
      const card = element("li", "similar-card");
      card.append(element("strong", "similar-word", item.word),
        element("span", "score", "유사도 " + score(item.score)));
      relatedCards.append(card);
    }
  } else if (definitions.length) {
    searchTitle.textContent = "설명과 가장 가까운 우리말";
  }
  const wordHeading = neighbors.length ? "h3" : "h2";
  for (const [index, item] of definitions.entries()) {
    const card = element("li", "search-card");
    const copy = element("div");
    const title = element("div", "word-line");
    title.append(element(wordHeading, "word", item.word));
    if (item.wordType) title.append(element("span", "word-type", item.wordType));
    copy.append(title, element("p", "definition", item.definition),
      element("p", "score", "검색 점수 " + score(item.score)));
    card.append(element("span", "rank", rank(index)), copy);
    searchCards.append(card);
  }
  return definitions.length || neighbors.length || reverse.status === "rejected"
    ? "" : "검색 결과를 찾지 못했습니다.";
});

const bridge = document.querySelector("#bridge");
const path = bridge.querySelector(".path");
const bridgeForm = bridge.querySelector("form");
const bridgeTraversal = bridge.querySelector(".bridge-traversal");
const bridgeCurrent = bridgeTraversal.querySelector(".bridge-current");
const bridgeRecent = bridgeTraversal.querySelector(".bridge-recent");
const bridgeRecentWords = bridgeRecent.querySelector(".bridge-recent-words");
const bridgeVisitCount = bridge.querySelector(".bridge-traversal-count");

const bridgeFeedback = bridge.querySelector(".status");
const bridgeCancel = bridge.querySelector(".bridge-cancel");
let activeBridge = null;
let bridgeStopping = Promise.resolve();

function setBridgeBusy(busy) {
  bridgeTraversal.hidden = !busy;
  bridgeCancel.hidden = !busy;
  if (busy) bridgeForm.setAttribute("aria-busy", "true");
  else bridgeForm.removeAttribute("aria-busy");
}

function bridgePause(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

function stopBridge() {
  const run = activeBridge;
  if (!run) return;
  activeBridge = null;
  run.controller.abort();
  setBridgeBusy(false);
  bridgeVisitCount.textContent = "";
  status(bridgeFeedback, "탐색을 중단했습니다.");
  bridgeStopping = run.job.then(async job => {
    if (!job) return;
    let result = await request("bridge/cancel", job);
    while (result.pending) {
      await bridgePause(200);
      result = await request("bridge/status", job);
    }
  }).catch(error => {
    if (!activeBridge) failure(bridgeFeedback, error);
  });
}

async function showBridgeProgress(run, job) {
  let shown = 0;
  let recent = [];
  while (activeBridge === run) {
    const result = await request("bridge/status", job, run.controller.signal);
    if (activeBridge !== run || !result.pending) return result;
    const progress = result.progress;
    if (progress && progress.visited > shown) {
      const first = Math.max(0, progress.words.length - (progress.visited - shown));
      const additions = progress.words.slice(first);
      recent = [...recent, ...additions].slice(-8);
      shown = progress.visited;
      bridgeRecentWords.replaceChildren(...recent.slice(0, -1).map(word =>
        element("li", additions.includes(word) ? "bridge-new-word" : "", word)));
      bridgeRecent.hidden = bridgeRecentWords.childElementCount === 0;

      const word = recent.at(-1);
      if (word && word !== bridgeCurrent.textContent) {
        bridgeCurrent.replaceChildren(element("strong", "", word));
      }
      bridgeVisitCount.textContent = `탐색한 단어 ${shown.toLocaleString("ko-KR")}개`;
    }
    await bridgePause(400);
  }
}

function showBridgePath(result) {
  bridgeTraversal.hidden = true;
  path.hidden = result.path.length === 0;
  const visited = result.progress?.visited ?? 0;
  bridgeVisitCount.textContent = visited ? `단어 ${visited.toLocaleString("ko-KR")}개를 살펴봤습니다.` : "";
  for (const [index, item] of result.path.entries()) {
    const step = element("li");
    step.style.setProperty("--step-delay", `${index * 115}ms`);
    if (index) {
      const arrow = element("span", "path-arrow", "→");
      arrow.setAttribute("aria-hidden", "true");
      step.append(arrow);
    }
    const node = element("div", "path-node");
    node.append(element("p", "word", item.word));
    const role = result.path.length === 1 ? "출발 · 도착"
      : index === 0 ? "출발" : index === result.path.length - 1 ? "도착" : "";
    if (role) node.append(element("p", "feature", role));
    if (index) node.append(element("p", "score", "유사도 " + score(item.score)));
    step.append(node);
    path.append(step);
  }
  if (result.limited) return "탐색 한도 안에서 연결을 찾지 못했습니다.";
  return result.path.length ? "" : "연결을 찾지 못했습니다.";
}

bridgeForm.addEventListener("submit", async event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(bridgeForm));
  if (!data.from.trim() || !data.to.trim()) {
    status(bridgeFeedback, "출발 단어와 도착 단어를 입력해 주세요.", true);
    return;
  }
  stopBridge();
  const run = { controller: new AbortController() };
  activeBridge = run;
  run.job = bridgeStopping.then(() => activeBridge === run
    ? request("bridge", { ...data, async: true }) : null);

  path.replaceChildren();
  path.hidden = true;
  bridgeTraversal.querySelector(".bridge-traversal-from").textContent = data.from.trim();
  bridgeTraversal.querySelector(".bridge-traversal-to").textContent = data.to.trim();
  bridgeCurrent.replaceChildren();
  bridgeRecentWords.replaceChildren();
  bridgeRecent.hidden = true;
  bridgeVisitCount.textContent = "";
  setBridgeBusy(true);
  status(bridgeFeedback, "두 단어를 잇는 경로를 찾고 있습니다…");

  try {
    const job = await run.job;
    if (activeBridge !== run) return;
    const result = await showBridgeProgress(run, job);
    if (activeBridge !== run) return;
    status(bridgeFeedback, result.cancelled ? "탐색을 중단했습니다." : showBridgePath(result));
  } catch (error) {
    if (activeBridge === run) {
      bridgeVisitCount.textContent = "";
      failure(bridgeFeedback, error);
    }
  } finally {
    if (activeBridge === run) {
      activeBridge = null;
      setBridgeBusy(false);
    }
  }
});
bridgeForm.addEventListener("input", stopBridge);
bridgeCancel.addEventListener("click", stopBridge);

const refine = document.querySelector("#refine");
const paragraph = refine.querySelector("textarea");
const work = refine.querySelector(".refine-work");
const refineStatus = refine.querySelector("#refine-status");
const refineForm = refine.querySelector("form");
const refineMirror = refine.querySelector(".refine-mirror");
const refineEmpty = refine.querySelector(".refine-empty");
const undoRefine = refine.querySelector(".refine-undo");
const repeatChoices = refine.querySelector(".repeat-choices");
const meaning = refine.querySelector("select");
const suggestions = refine.querySelector(".suggestions");
const suggestStatus = refine.querySelector(".suggest-status");
const refineSelection = refine.querySelector(".refine-inspector-section");

let analysis = null;
let repeat = null;
let activeIndex = 0;
let previewTimer;
let previewRequest;
let suggestionRequest;
let analysisTimer;
let analysisRequest;
let previousText = null;
let applying = false;

function clearHoverPreview() {
  clearTimeout(previewTimer);
  previewRequest?.abort();
  renderRefineMarks();
}

function clearSuggestions() {
  suggestionRequest?.abort();
  suggestions.replaceChildren();
  status(suggestStatus, "");
  clearHoverPreview();
}

function clearAnalysis() {
  analysis = null;
  repeat = null;
  work.hidden = true;
  refineSelection.hidden = true;
  refineEmpty.hidden = false;
  refineEmpty.textContent = "문장을 쓰면 이곳에 반복 표현이 표시됩니다.";
  renderRefineMarks();
  clearSuggestions();
}

function chip(label, activate) {
  const button = element("button", "chip", label);
  button.type = "button";
  button.setAttribute("aria-pressed", "false");
  button.addEventListener("click", () => activate(button));
  return button;
}

function pressOnly(group, active) {
  for (const button of group.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button === active));
  }
}

function chooseRepeat(row, button, selectedIndex = Math.min(1, row.spans.length - 1)) {
  clearHoverPreview();
  if (repeat === row) {
    activeIndex = selectedIndex;
    refreshRefineSelection();
    return;
  }
  repeat = row;
  activeIndex = selectedIndex;
  pressOnly(repeatChoices, button);
  meaning.replaceChildren(new Option("뜻을 선택하세요", ""));
  for (const item of row.meanings) meaning.add(new Option(item.definition, String(item.senseId)));
  if (row.meanings.length === 1) meaning.selectedIndex = 1;
  refineSelection.hidden = false;
  meaning.hidden = !row.meanings.length;
  refreshRefineSelection();
  loadRefineSuggestions();
}

function refreshRefineSelection() {
  refine.querySelector(".picked-word").textContent = repeat.word + " · " + (activeIndex + 1) + "번째";
  renderRefineMarks();
}

function renderRefineMarks(previewText) {
  const previewing = previewText !== undefined;
  const text = previewing ? previewText : paragraph.value;
  const nodes = [];
  let cursor = 0;
  for (const { start, end, row, index } of analysis?.marks ?? []) {
    const selected = row === repeat && index === activeIndex;
    if (start < cursor || (previewing && !selected)) continue;
    const markEnd = previewing ? end + text.length - paragraph.value.length : end;
    nodes.push(text.slice(cursor, start),
      element("mark", selected ? "is-current" : "", text.slice(start, markEnd)));
    cursor = markEnd;
  }
  nodes.push(text.slice(cursor), "\u200b");
  paragraph.classList.toggle("is-refine-preview", previewing);
  refineMirror.classList.toggle("is-refine-preview", previewing);
  refineMirror.replaceChildren(...nodes);
  refineMirror.scrollTop = paragraph.scrollTop;
}

function scheduleAnalysis(delay = 420) {
  clearTimeout(analysisTimer);
  analysisRequest?.abort();
  clearAnalysis();
  status(refineStatus, "");
  const text = paragraph.value;
  if (!text.trim() || encoder.encode(text).length > textLimit) return;
  refineEmpty.textContent = "반복 표현을 확인하는 중…";
  analysisTimer = setTimeout(async () => {
    const controller = new AbortController();
    analysisRequest = controller;
    try {
      const { repeats } = await request("refine/analyze", { text }, controller.signal);
      if (controller.signal.aborted || paragraph.value !== text) return;
      if (!repeats.length) {
        refineEmpty.textContent = "반복 표현이 없습니다.";
        return;
      }
      const bytes = encoder.encode(text);
      const marks = repeats.flatMap(row => row.spans.map((span, index) => ({
        start: decoder.decode(bytes.subarray(0, span.start)).length,
        end: decoder.decode(bytes.subarray(0, span.start + span.length + span.tail)).length,
        row, index,
      }))).sort((a, b) => a.start - b.start);
      analysis = { text, repeats, marks };
      repeatChoices.replaceChildren(...repeats.map(row =>
        chip(row.word + " · " + row.count + "회", button => chooseRepeat(row, button))));
      refineEmpty.hidden = true;
      work.hidden = false;
      status(refineStatus, "반복 표현 " + repeats.length + "개");
      renderRefineMarks();
    } catch (error) {
      if (controller.signal.aborted || paragraph.value !== text) return;
      refineEmpty.textContent = "반복 표현을 표시할 수 없습니다.";
      failure(refineStatus, error);
    }
  }, delay);
}

refineForm.addEventListener("submit", event => {
  event.preventDefault();
  scheduleAnalysis(0);
});
paragraph.addEventListener("scroll", () => { refineMirror.scrollTop = paragraph.scrollTop; });
paragraph.addEventListener("click", () => {
  if (!analysis || paragraph.selectionStart !== paragraph.selectionEnd) return;
  const caret = paragraph.selectionStart;
  const mark = analysis.marks.find(item => item.start <= caret && caret < item.end);
  if (mark) chooseRepeat(mark.row, repeatChoices.children[analysis.repeats.indexOf(mark.row)], mark.index);
});
paragraph.addEventListener("input", event => {
  previousText = null;
  undoRefine.hidden = true;
  if (event.isComposing) {
    clearTimeout(analysisTimer);
    analysisRequest?.abort();
    clearAnalysis();
    status(refineStatus, "");
    return;
  }
  scheduleAnalysis();
});
paragraph.addEventListener("compositionend", () => scheduleAnalysis());
meaning.addEventListener("change", loadRefineSuggestions);

async function loadRefineSuggestions() {
  clearSuggestions();
  if (!analysis || !repeat) return;
  if (meaning.hidden) {
    status(suggestStatus, "선택할 뜻풀이가 없습니다.");
    return;
  }
  if (!meaning.value) return;
  const controller = new AbortController();
  suggestionRequest = controller;
  status(suggestStatus, "대체어를 찾는 중…");
  try {
    const data = await request("refine/suggest", {
      text: analysis.text, word: repeat.word, senseId: Number(meaning.value),
    }, controller.signal);
    if (controller.signal.aborted) return;
    for (const item of data.results) {
      const button = element("button", "chip", item.word);
      button.type = "button";
      button.addEventListener("pointerenter", () => queueRefinePreview(item.word));
      button.addEventListener("pointerleave", clearHoverPreview);
      button.addEventListener("focus", () => {
        if (button.matches(":focus-visible")) queueRefinePreview(item.word);
      });
      button.addEventListener("blur", clearHoverPreview);
      button.addEventListener("click", () => applyRefineSuggestion(item.word));
      suggestions.append(button);
    }
    status(suggestStatus, data.results.length ? "" : "대체어를 찾지 못했습니다.");
  } catch (error) {
    if (!controller.signal.aborted) failure(suggestStatus, error);
  }
}

function queueRefinePreview(replacement) {
  clearHoverPreview();
  if (applying || !analysis || !repeat) return;
  const text = analysis.text;
  const word = repeat.word;
  const selected = [activeIndex];
  previewTimer = setTimeout(async () => {
    const controller = new AbortController();
    previewRequest = controller;
    try {
      const result = await request("refine/apply", { text, word, replacement, selected }, controller.signal);
      if (!controller.signal.aborted && paragraph.value === text) renderRefineMarks(result.text);
    } catch (error) {
      if (!controller.signal.aborted) failure(suggestStatus, error);
    }
  }, 120);
}

async function applyRefineSuggestion(replacement) {
  if (applying || !analysis || !repeat) return;
  clearHoverPreview();
  const source = analysis;
  const row = repeat;
  const index = activeIndex;
  const sense = meaning.value;
  const stillCurrent = () => analysis === source && repeat === row && activeIndex === index
    && paragraph.value === source.text && meaning.value === sense;
  applying = true;
  try {
    const result = await request("refine/apply", {
      text: source.text, word: row.word, replacement, selected: [index],
    });
    if (!stillCurrent()) return;
    previousText = source.text;
    undoRefine.hidden = false;
    paragraph.value = result.text;
    const mark = source.marks.find(item => item.row === row && item.index === index);
    if (mark) paragraph.setSelectionRange(mark.start, mark.start);
    updateBytes(paragraph);
    scheduleAnalysis();
    status(refineStatus, "대체어를 적용했습니다.");
    paragraph.focus({ preventScroll: true });
  } catch (error) {
    if (stillCurrent()) failure(suggestStatus, error);
  } finally {
    applying = false;
  }
}

undoRefine.addEventListener("click", () => {
  if (previousText === null) return;
  paragraph.value = previousText;
  previousText = null;
  undoRefine.hidden = true;
  updateBytes(paragraph);
  scheduleAnalysis();
  paragraph.focus();
});

for (const textarea of document.querySelectorAll("body > main textarea, .d2-query-form textarea")) {
  textarea.addEventListener("input", () => updateBytes(textarea));
  textarea.addEventListener("keydown", event => {
    if (event.key !== "Enter" || (!event.ctrlKey && !event.metaKey) ||
        event.shiftKey || event.altKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (!event.repeat) textarea.form.requestSubmit();
  });
  updateBytes(textarea);
}
window.addEventListener("hashchange", () => {
  showView();
  window.scrollTo(0, 0);
});
showView();


function initD2Prototype() {
  const concept = new URLSearchParams(location.search).get("concept") ?? document.body.dataset.defaultConcept;
  if (concept !== "d2") return;

  document.body.classList.add("concept-d2");
  const prototype = document.querySelector("[data-d2-prototype]");
  prototype.hidden = false;

  const layout = prototype.querySelector(".d2-layout");
  const serviceView = prototype.querySelector(".d2-service-view");
  const serviceLinks = [...prototype.querySelectorAll(".d2-service-nav a[href^='#']")];
  serviceView.append(bridge, document.querySelector("#refine"));
  const gameView = prototype.querySelector(".d2-game-view");
  const gameRoot = gameView.querySelector(".malmoi-game");
  let gameMounted = false;

  function syncServices() {
    const playing = location.hash === "#game" || location.hash.startsWith("#game/");
    layout.hidden = playing || search.hidden;
    serviceView.hidden = playing || !search.hidden;
    gameView.hidden = !playing;
    if (playing && !gameMounted) {
      mountGame(gameRoot, { integratedGame: true });
      gameMounted = true;
    }
    for (const link of serviceLinks) {
      const active = playing ? link.hash === "#game"
        : layout.hidden ? link.hash === location.hash : link.hash === "#search";
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
  }

  window.addEventListener("hashchange", syncServices);
  syncServices();

  const form = prototype.querySelector(".d2-query-form");
  const field = form.elements.text;
  const button = form.querySelector("button");
  const results = prototype.querySelector(".d2-results");
  const count = prototype.querySelector(".d2-result-count");
  const searchLine = prototype.querySelector(".d2-search-line");
  const searchDescription = prototype.querySelector(".d2-search-description");
  let searchByDescription = false;
  searchDescription.addEventListener("click", () => {
    searchByDescription = true;
    form.requestSubmit();
  });
  const detail = prototype.querySelector(".d2-detail");
  const emptyDetail = prototype.querySelector(".d2-detail-empty");
  const detailWord = detail.querySelector(".d2-detail-word");
  const detailType = detail.querySelector(".d2-detail-type");
  const detailDefinition = detail.querySelector(".d2-detail-definition");
  const findRelated = detail.querySelector(".d2-find-related");
  const relatedStatus = detail.querySelector(".d2-related-status");
  const relatedList = detail.querySelector(".d2-related-list");
  let selectedWord = null;
  let relatedController;

  function clearRelated() {
    relatedController?.abort();
    relatedStatus.textContent = "";
    relatedList.replaceChildren();
    findRelated.disabled = false;
  }

  detail.querySelector(".d2-start-bridge").addEventListener("click", () => {
    if (!selectedWord) return;
    stopBridge();
    bridgeForm.elements.from.value = selectedWord;
    location.hash = "#bridge";
    requestAnimationFrame(() => bridgeForm.elements.to.focus());
  });

  findRelated.addEventListener("click", async () => {
    if (!selectedWord) return;
    clearRelated();
    const word = selectedWord;
    const controller = new AbortController();
    relatedController = controller;
    findRelated.disabled = true;
    relatedStatus.textContent = "비슷한 말을 찾는 중";
    try {
      const response = await request("similar", { word }, controller.signal);
      if (controller.signal.aborted) return;
      const words = response.results ?? [];
      relatedStatus.textContent = words.length ? "비슷한 말" : "비슷한 말을 찾지 못했습니다.";
      relatedList.replaceChildren(...words.map(item => {
        const row = element("li");
        const link = element("button", "", item.word);
        link.type = "button";
        link.addEventListener("click", () => {
          field.value = item.word;
          form.requestSubmit();
        });
        row.append(link);
        return row;
      }));
    } catch (error) {
      if (!controller.signal.aborted) relatedStatus.textContent = errorDetail(error);
    } finally {
      if (!controller.signal.aborted) findRelated.disabled = false;
    }
  });

  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const queryWord = form.querySelector(".d2-query-word");
  const queryPos = form.querySelector(".d2-query-pos");
  const previewWords = ["가다듬다", "가라앉다", "가랑비", "갈무리", "갈피"];

  const shortPos = new Map([
    ["명사", "명"], ["동사", "동"], ["형용사", "형"], ["부사", "부"],
    ["대명사", "대"], ["수사", "수"], ["관형사", "관"], ["감탄사", "감"], ["조사", "조"],
  ]);

  function formatPos(pos) {
    return "「" + (shortPos.get(pos) ?? pos) + "」";
  }

  function setHeadword(word = "···", partOfSpeech = "") {
    queryWord.textContent = word;
    queryPos.textContent = partOfSpeech ? formatPos(partOfSpeech) : "";
    queryPos.hidden = !partOfSpeech;
  }

  function resetResults() {
    selectedWord = null;
    clearRelated();
    results.replaceChildren();
    count.textContent = "";
    searchDescription.hidden = true;
    detail.hidden = true;
    emptyDetail.hidden = false;
    setHeadword();
  }

  field.addEventListener("input", () => {
    resetResults();
    searchLine.textContent = "";
  });

  field.addEventListener("keydown", event => {
    if (event.defaultPrevented || event.key !== "Enter" || event.shiftKey ||
        event.altKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (!event.repeat) form.requestSubmit();
  });

  const hitFacts = detail.querySelector(".d2-hit-facts");
  const ranking = detail.querySelector(".d2-ranking");
  const rankingFacts = detail.querySelector(".d2-ranking-facts");

  function renderFacts(list, facts) {
    list.replaceChildren(...facts
      .filter(([, value]) => value != null && value !== "")
      .flatMap(([label, value]) => [element("dt", "", label), element("dd", "", value)]));
  }

  function renderRanking(item) {
    renderFacts(hitFacts, [
      ["결과 순위", item.rank ? item.rank + "위" : null],
      ["검색 점수", Number.isFinite(item.score) ? item.score.toFixed(5) : null],
      ["품사", item.partOfSpeech],
      ["어종", item.wordType],
    ]);
    ranking.hidden = !item.ranking;
    const source = key => {
      const match = item.ranking?.[key];
      return match ? `${match.rank}위 · 기여 ${match.contribution.toFixed(5)}` : "후보 범위 밖";
    };
    renderFacts(rankingFacts, [
      ["어휘 · C11", source("native")],
      ["의미 · BGE-M3", source("dense")],
      ["뜻풀이 ID", item.senseId],
    ]);
  }

  let detailMotion;

  function revealDetail() {
    if (reducedMotion) return;
    detailMotion?.cancel();
    detailMotion = detail.animate([
      { opacity: 0, transform: "translateY(13px)" },
      { opacity: 1, transform: "translateY(0)" },
    ], { duration: 320, easing: "cubic-bezier(.2,.75,.25,1)" });
  }

  function selectResult(li, item) {
    for (const row of results.children) {
      const selected = row === li;
      row.classList.toggle("is-selected", selected);
      row.querySelector("button").setAttribute("aria-pressed", String(selected));
    }
    selectedWord = item.word;
    clearRelated();
    setHeadword(item.displayWord || item.word, item.partOfSpeech);
    detailWord.textContent = item.displayWord || item.word;
    detailType.textContent = item.partOfSpeech ? formatPos(item.partOfSpeech) : "";
    renderRanking(item);
    detailDefinition.textContent = item.displayDefinition ?? item.definition ?? "";
    emptyDetail.hidden = true;
    detail.hidden = false;
    revealDetail();
  }

  function renderResults(items) {
    results.replaceChildren();
    const shown = items;
    count.textContent = shown.length ? shown.length + "개" : "";

    for (const [index, item] of shown.entries()) {
      const li = element("li", "d2-result");
      li.style.setProperty("--d2-delay", (index * 24) + "ms");
      const hit = element("button", "d2-result-hit");
      hit.type = "button";
      const word = element("strong", "d2-result-word", item.displayWord || item.word);
      hit.setAttribute("aria-pressed", "false");
      const entry = element("span", "d2-result-entry");
      entry.append(word);
      if (item.partOfSpeech) entry.append(element("span", "d2-result-type", " " + formatPos(item.partOfSpeech)));
      const definition = item.displayDefinition ?? item.definition;
      if (definition) entry.append(" " + definition);
      const stat = element("span", "d2-result-stat", Number.isFinite(item.score) ? item.score.toFixed(4) : "");
      stat.title = "검색 점수";
      hit.append(element("span", "d2-result-order", rank(index)), entry, stat);
      li.append(hit);
      hit.addEventListener("click", () => selectResult(li, item));
      results.append(li);
    }

    requestAnimationFrame(() => {
      for (const li of results.children) li.classList.add("is-visible");
      if (results.firstElementChild && shown[0]) {
        selectResult(results.firstElementChild, shown[0]);
      }
    });
    return shown;
  }

  function openWorkspace() {
    if (!layout.classList.contains("is-landing")) return;
    const start = form.getBoundingClientRect();
    layout.classList.remove("is-landing");
    syncServices();
    if (reducedMotion) return;
    const end = form.getBoundingClientRect();
    form.animate([
      { transform: `translate(${start.left - end.left}px, ${start.top - end.top}px)`,
        width: `${start.width}px` },
      { transform: "translate(0, 0)", width: `${end.width}px` },
    ], { duration: 440, easing: "cubic-bezier(.2,.75,.25,1)" });
    layout.classList.add("is-opening");
    layout.addEventListener("animationend", event => {
      if (event.animationName === "d2-workspace-reveal") layout.classList.remove("is-opening");
    }, { once: true });
  }

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const text = field.value.trim();
    const intent = searchByDescription ? "description" : "auto";
    searchByDescription = false;
    if (!text || button.disabled) return;

    openWorkspace();
    button.disabled = true;
    field.readOnly = true;
    resetResults();
    searchLine.textContent = "찾는 중";
    layout.classList.add("is-seeking");
    let seekTimer;
    let seekMotion;
    if (!reducedMotion) {
      let index = 0;
      const advance = () => {
        setHeadword(previewWords[index]);
        index = (index + 1) % previewWords.length;
        seekMotion?.cancel();
        seekMotion = queryWord.animate([
          { opacity: 0, transform: "translateY(8px)", filter: "blur(2px)" },
          { opacity: 1, transform: "translateY(0)", filter: "blur(0)" },
          { opacity: .55, transform: "translateY(-3px)", offset: 1 },
        ], { duration: 110, easing: "ease-out" });
      };
      advance();
      seekTimer = setInterval(advance, 115);
    }

    try {
      const response = await request("search", { text, intent, displayMetadata: true });
      setHeadword();
      const shown = renderResults(response.results ?? []);
      const wordSearch = response.intent === "word";
      searchDescription.hidden = !wordSearch;
      searchLine.textContent = wordSearch
        ? (shown.length ? "비슷한 말" : "비슷한 말을 찾지 못했습니다.")
        : (shown.length ? "가까운 표제어" : "검색 결과 없음");
    } catch (error) {
      setHeadword();
      searchLine.textContent = errorDetail(error);
    } finally {
      clearInterval(seekTimer);
      seekMotion?.cancel();
      layout.classList.remove("is-seeking");
      button.disabled = false;
      field.readOnly = false;
    }
  });
}

initD2Prototype();
