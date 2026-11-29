"use strict";

const textLimit = 8192;
const encoder = new TextEncoder();
const decoder = new TextDecoder();
const views = [...document.querySelectorAll("main > section")];
const navLinks = [...document.querySelectorAll("nav a[href^='#']")];

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function showView() {
  const id = views.some(view => "#" + view.id === location.hash) ? location.hash.slice(1) : "search";
  for (const view of views) view.hidden = view.id !== id;
  for (const link of navLinks) {
    if (link.hash === "#" + id) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.body.classList.toggle("home", id === "search" && search.classList.contains("search-home"));
}

function status(node, message, error = false) {
  node.textContent = message;
  node.dataset.error = String(error);
}

function updateBytes(field) {
  const bytes = encoder.encode(field.value).length;
  const count = field.form.querySelector(".bytes");
  count.textContent = bytes ? bytes.toLocaleString("ko-KR") + " / 8,192 B" : "";
  count.classList.toggle("over-limit", bytes > textLimit);
  field.setCustomValidity(bytes > textLimit ? "UTF-8 기준 8,192바이트까지 입력할 수 있습니다." : "");
}

async function request(path, data) {
  const response = await fetch("/api/" + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "서버에서 요청을 처리할 수 없습니다.");
  return result;
}

function failure(node, error) {
  const detail = error instanceof TypeError || error instanceof SyntaxError
    ? "로컬 서버에 연결할 수 없습니다."
    : error.message;
  status(node, detail, true);
}

function submit(view, path, busyMessage, onStart, onResult) {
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
      const result = await request(path, data);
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

const search = document.querySelector("#search");
const searchCards = search.querySelector(".search-results");
submit(search, "search", "우리말을 찾고 있습니다…", () => {
  search.classList.remove("search-home");
  search.classList.add("search-reported");
  search.querySelector(".surface").hidden = false;
  status(search.querySelector(".home-status"), "");
  searchCards.replaceChildren();
  showView();
}, result => {
  for (const [index, item] of result.results.entries()) {
    const card = element("li", "search-card");
    const copy = element("div");
    const title = element("div", "word-line");
    title.append(element("h2", "word", item.word));
    if (item.wordType) title.append(element("span", "word-type", item.wordType));
    copy.append(title, element("p", "definition", item.definition),
      element("p", "score", "검색 점수 " + score(item.score)));
    card.append(element("span", "rank", rank(index)), copy);
    searchCards.append(card);
  }
  return result.results.length ? "" : "설명과 일치하는 결과를 찾지 못했습니다.";
});

const similar = document.querySelector("#similar");
const similarCards = similar.querySelector(".similar-results");
submit(similar, "similar", "비슷한 말을 찾고 있습니다…", () => {
  similarCards.replaceChildren();
}, (result, data) => {
  similar.querySelector("h1").textContent = "‘" + data.word.trim() + "’와 가까운 우리말";
  for (const [index, item] of result.results.entries()) {
    const card = element("li", "similar-card");
    card.append(element("p", "feature", rank(index)), element("h2", "word", item.word),
      element("p", "score", "유사도 점수 " + score(item.score)));
    similarCards.append(card);
  }
  return result.results.length ? "" : "사전에서 비슷한 말을 찾지 못했습니다.";
});

const bridge = document.querySelector("#bridge");
const path = bridge.querySelector(".path");
const bridgeForm = bridge.querySelector("form");
submit(bridge, "bridge", "두 단어를 잇는 경로를 찾고 있습니다…", () => {
  path.replaceChildren();
  path.hidden = true;
}, result => {
  path.hidden = result.path.length === 0;
  for (const [index, item] of result.path.entries()) {
    const step = element("li");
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
  return result.path.length ? "" : "연결을 찾지 못했습니다.";
});
bridge.querySelector(".swap").addEventListener("click", () => {
  if (bridgeForm.hasAttribute("aria-busy")) return;
  const start = bridgeForm.elements.from;
  const end = bridgeForm.elements.to;
  [start.value, end.value] = [end.value, start.value];
  if (start.value && end.value) bridgeForm.requestSubmit();
  else start.focus();
});

const refine = document.querySelector("#refine");
const paragraph = refine.querySelector("textarea");
const work = refine.querySelector(".refine-work");
const refineStatus = refine.querySelector(".surface .status");
const repeatChoices = refine.querySelector(".repeat-choices");
const meaning = refine.querySelector("select");
const suggestions = refine.querySelector(".suggestions");
const suggestButton = refine.querySelector(".suggest");
const suggestStatus = refine.querySelector(".suggest-status");
const occurrences = refine.querySelector(".occurrences");
const previewButton = refine.querySelector(".preview");
const applyButton = refine.querySelector(".apply");
const previewText = refine.querySelector(".preview-text");
const initialPreview = "후보와 위치를 골라 미리보기를 확인하세요.";

let analysis = null;
let repeat = null;
let replacement = "";
let preview = null;
let revision = 0;
let suggesting = false;
let previewing = false;

function selectedPositions() {
  return [...occurrences.querySelectorAll("input:checked")].map(input => Number(input.value));
}

function refreshRefineButtons() {
  suggestButton.disabled = suggesting || !repeat || meaning.value === "";
  previewButton.disabled = previewing || !replacement || selectedPositions().length === 0;
  applyButton.disabled = preview === null;
}

function invalidatePreview() {
  revision++;
  preview = null;
  previewText.textContent = initialPreview;
  refreshRefineButtons();
}

function clearSuggestions() {
  replacement = "";
  suggestions.replaceChildren();
  status(suggestStatus, "");
  invalidatePreview();
}

function clearAnalysis() {
  analysis = null;
  repeat = null;
  work.hidden = true;
  refine.classList.remove("refine-reported");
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

function chooseRepeat(row, button) {
  repeat = row;
  pressOnly(repeatChoices, button);
  refine.querySelector(".picked-word").textContent = row.word;
  meaning.replaceChildren(new Option("뜻을 선택하세요", ""));
  for (const item of row.meanings) meaning.add(new Option(item.definition, String(item.senseId)));
  if (!row.meanings.length) meaning.replaceChildren(new Option("단어 전체 기준", "-1"));
  if (row.meanings.length === 1) meaning.selectedIndex = 1;

  const bytes = encoder.encode(analysis.text);
  occurrences.replaceChildren();
  for (const [index, span] of row.spans.entries()) {
    const end = span.start + span.length + span.tail;
    const before = Array.from(decoder.decode(bytes.subarray(0, span.start))).slice(-12).join("");
    const matched = decoder.decode(bytes.subarray(span.start, end));
    const after = Array.from(decoder.decode(bytes.subarray(end))).slice(0, 12).join("");
    const label = element("label");
    const checkbox = element("input");
    checkbox.type = "checkbox";
    checkbox.value = String(index);
    checkbox.checked = index !== 0;
    const snippet = element("span");
    snippet.append((index + 1) + ". " + before, element("mark", "", matched), after);
    label.append(checkbox, snippet);
    occurrences.append(label);
  }
  refine.querySelector(".occurrence-note").textContent = row.spans.length < row.count
    ? "처음 " + row.spans.length + "곳을 선택할 수 있습니다."
    : "기본값은 첫 번째 위치를 남깁니다.";
  clearSuggestions();
}

submit(refine, "refine/analyze", "문단에서 반복 단어를 찾고 있습니다…", clearAnalysis,
  (result, data) => {
    if (paragraph.value !== data.text) return "";
    if (!result.repeats.length) return "문단에서 반복 단어를 찾지 못했습니다.";
    analysis = { text: data.text };
    refine.querySelector(".original").textContent = analysis.text;
    repeatChoices.replaceChildren();
    for (const row of result.repeats) {
      const label = row.word + " · " + row.count + "회";
      repeatChoices.append(chip(label, button => chooseRepeat(row, button)));
    }
    work.hidden = false;
    refine.classList.add("refine-reported");
    chooseRepeat(result.repeats[0], repeatChoices.firstElementChild);
    return "";
  });

meaning.addEventListener("change", clearSuggestions);
occurrences.addEventListener("change", invalidatePreview);
paragraph.addEventListener("input", () => {
  clearAnalysis();
  status(refineStatus, "");
});

suggestButton.addEventListener("click", async () => {
  clearSuggestions();
  const activeAnalysis = analysis;
  const activeRepeat = repeat;
  const senseId = Number(meaning.value);
  const stillCurrent = () => analysis === activeAnalysis && repeat === activeRepeat
    && meaning.value !== "" && Number(meaning.value) === senseId;
  suggesting = true;
  refreshRefineButtons();
  status(suggestStatus, "대체 후보를 찾고 있습니다…");
  try {
    const data = await request("refine/suggest", { text: analysis.text, word: repeat.word, senseId });
    if (!stillCurrent()) return;
    for (const item of data.results) {
      suggestions.append(chip(item.word, button => {
        replacement = item.word;
        pressOnly(suggestions, button);
        invalidatePreview();
      }));
    }
    status(suggestStatus, data.results.length ? "" : "이 뜻의 대체 후보를 찾지 못했습니다.");
  } catch (error) {
    if (stillCurrent()) failure(suggestStatus, error);
  } finally {
    suggesting = false;
    refreshRefineButtons();
  }
});

previewButton.addEventListener("click", async () => {
  const version = revision;
  const data = { text: analysis.text, word: repeat.word, replacement, selected: selectedPositions() };
  preview = null;
  previewing = true;
  refreshRefineButtons();
  status(refineStatus, "바꾼 문장을 미리 보고 있습니다…");
  try {
    const result = await request("refine/apply", data);
    if (revision !== version) return;
    preview = result.text;
    previewText.textContent = preview;
  } catch (error) {
    if (revision === version) failure(refineStatus, error);
  } finally {
    previewing = false;
    if (refineStatus.textContent === "바꾼 문장을 미리 보고 있습니다…") status(refineStatus, "");
    refreshRefineButtons();
  }
});

applyButton.addEventListener("click", () => {
  paragraph.value = preview;
  updateBytes(paragraph);
  clearAnalysis();
  status(refineStatus, "선택한 위치에 변경을 적용했습니다.");
  paragraph.focus();
});

for (const textarea of document.querySelectorAll("textarea")) {
  textarea.addEventListener("input", () => updateBytes(textarea));
  updateBytes(textarea);
}
window.addEventListener("hashchange", () => {
  showView();
  window.scrollTo(0, 0);
});
showView();
