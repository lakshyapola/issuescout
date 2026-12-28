// Text from GitHub is always added with textContent, never as HTML,
// so nothing in an issue title can run as code on this page.

const form = document.querySelector("#search");
const statusLine = document.querySelector("#status");
const results = document.querySelector("#results");
const pages = document.querySelector("#pages");
const previousButton = document.querySelector("#previous");
const nextButton = document.querySelector("#next");
const template = document.querySelector("#repo-template");

let currentPage = 1;
let currentSearch = null; // lets a new search cancel the old one

async function getJson(url, { signal, method } = {}) {
  let response;
  try {
    response = await fetch(url, { signal, method });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error("Could not reach IssueScout. Is it still running?");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const known = typeof data.detail === "string";
    throw new Error(known ? data.detail : "Something went wrong. Check the filters and try again.");
  }
  return data;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function link(text, url) {
  const node = element("a", text);
  node.href = url;
  node.target = "_blank";
  node.rel = "noopener";
  return node;
}

function formatDate(text) {
  return new Date(text).toLocaleDateString(undefined, { dateStyle: "medium" });
}

function count(number, word) {
  return `${number.toLocaleString()} ${word}${number === 1 ? "" : "s"}`;
}

// ---- Search ----

function searchParams() {
  const params = new URLSearchParams();
  for (const [name, value] of new FormData(form)) {
    if (value !== "") params.set(name, value);
  }
  return params;
}

async function search(page) {
  currentSearch?.abort();
  const thisSearch = new AbortController();
  currentSearch = thisSearch;

  const params = searchParams();
  params.set("page", page);
  statusLine.className = "";
  statusLine.textContent = "Searching GitHub…";
  results.replaceChildren();
  pages.hidden = true;

  try {
    const data = await getJson(`/api/repos?${params}`, { signal: thisSearch.signal });
    currentPage = page;
    showResults(data, params.has("min_score"));
  } catch (error) {
    if (error.name === "AbortError") return;
    statusLine.className = "error";
    statusLine.textContent = error.message;
  }
}

function showResults(data, scoredOnly) {
  let message = `${count(data.total, "project")} found.`;
  if (data.total === 0) message = "No projects found. Try fewer words or looser filters.";
  if (scoredOnly) {
    message += " Health score filters cover only the projects in IssueScout's daily check.";
  }
  if (!data.complete) message += " GitHub's search ran out of time, so some may be missing.";
  statusLine.textContent = message;

  results.replaceChildren(...data.repos.map(repoCard));
  pages.hidden = currentPage === 1 && !data.has_next;
  previousButton.disabled = currentPage === 1;
  nextButton.disabled = !data.has_next;
  document.querySelector("#page-number").textContent = `Page ${currentPage}`;
}

function repoCard(repo) {
  const card = template.content.cloneNode(true);
  const name = card.querySelector(".name");
  name.textContent = repo.name;
  name.href = repo.url;
  card.querySelector(".description").textContent = repo.description ?? "No description.";
  card.querySelector(".facts").textContent =
    `${count(repo.stars, "star")} · updated ${formatDate(repo.pushed_at)}` +
    (repo.score === undefined ? "" : ` · health score ${repo.score}/100`);

  const issues = card.querySelector(".issues");
  const beginnerOnly = issues.querySelector("input");
  const loadIssues = loader(issues, "Loading issues…", async () => {
    const onlyBeginner = beginnerOnly.checked;
    const data = await getJson(`/api/repos/${repo.name}/issues?beginner=${onlyBeginner}`);
    return issueNodes(data, repo.name, onlyBeginner);
  });
  beginnerOnly.addEventListener("change", loadIssues);

  loader(
    card.querySelector(".health"),
    "Working out the score. This can take up to a minute…",
    async () => healthNodes(await getJson(`/api/repos/${repo.name}/health`)),
  );
  return card;
}

// Fill a section the first time it is opened. After an error, opening it
// again retries. With alwaysReload, every opening loads it again.
// Returns a function that reloads it.
function loader(details, waitingText, getNodes, alwaysReload = false) {
  const content = details.querySelector(".content");
  let started = false;
  let latest = 0;

  async function load() {
    const thisLoad = ++latest;
    started = true;
    content.replaceChildren(element("p", waitingText, "note"));
    let nodes;
    try {
      nodes = await getNodes();
    } catch (error) {
      nodes = [element("p", error.message, "error")];
      if (thisLoad === latest) started = false;
    }
    if (thisLoad === latest) content.replaceChildren(...nodes);
  }

  details.addEventListener("toggle", () => {
    if (details.open && (alwaysReload || !started)) load();
  });
  return load;
}

// ---- Issues ----

function issueNodes(data, repoName, onlyBeginner) {
  const nodes = [];
  if (data.issues.length === 0) {
    const kind = onlyBeginner ? "open issues with a beginner label" : "open issues";
    nodes.push(element("p", `No ${kind} found.`));
  } else {
    const list = element("ul", undefined, "issue-list");
    for (const issue of data.issues) {
      const item = element("li");
      const labels = issue.labels.length ? ` · ${issue.labels.join(", ")}` : "";
      item.append(
        link(issue.title, issue.url),
        element(
          "p",
          `#${issue.number} · opened ${formatDate(issue.created_at)} · ` +
            `${count(issue.comments, "comment")}${labels}`,
          "note",
        ),
        issueTags({ ...issue, repo: repoName }),
      );
      list.append(item);
    }
    nodes.push(list);
  }
  if (data.issues.some((issue) => !issue.fix_checked)) {
    nodes.push(
      element("p", "Some issues could not be checked for an open fix. Look at the issue first.", "note"),
    );
  }
  if (!data.complete) {
    nodes.push(element("p", "This is a very big project, so older issues were not checked.", "note"));
  }
  return nodes;
}

// The row under an issue: warnings that it may be taken, and a save button.
function issueTags(issue) {
  const row = element("div", undefined, "tags");
  if (issue.open === false) row.append(element("span", "Closed", "tag"));
  if (issue.assigned) row.append(element("span", "Already assigned", "tag"));
  if (issue.fix_url) {
    const tag = link("Has an open fix", issue.fix_url);
    tag.className = "tag";
    row.append(tag);
  }
  row.append(saveButton(issue));
  return row;
}

// ---- Saved issues ----

const savedSection = document.querySelector("#saved");
const savedUrls = new Set();

function saveButton(issue) {
  const button = element("button");
  button.type = "button";
  button.dataset.url = issue.url;
  button.dataset.title = issue.title;
  showSaved(button);
  button.addEventListener("click", async () => {
    const saving = !savedUrls.has(issue.url);
    button.disabled = true;
    try {
      await getJson(`/api/saved/${issue.repo}/${issue.number}`, { method: saving ? "PUT" : "DELETE" });
      if (saving) savedUrls.add(issue.url);
      else savedUrls.delete(issue.url);
      savedChanged();
    } catch (error) {
      button.parentElement.querySelector(".error")?.remove();
      button.after(element("span", error.message, "error"));
    }
    button.disabled = false;
  });
  return button;
}

function showSaved(button) {
  const saved = savedUrls.has(button.dataset.url);
  button.textContent = saved ? "Remove from saved" : "Save";
  button.setAttribute("aria-label", `${button.textContent}: ${button.dataset.title}`);
}

// Update every save button, the count, and the saved list if it is open.
function savedChanged() {
  document.querySelectorAll("button[data-url]").forEach(showSaved);
  document.querySelector("#saved-count").textContent = `(${savedUrls.size})`;
  if (savedSection.open) loadSaved();
}

const loadSaved = loader(savedSection, "Checking your saved issues…", async () => {
  const { issues } = await getJson("/api/saved?check_status=true");
  if (issues.length === 0) return [element("p", "Nothing saved yet. Open a project's issues and choose Save.")];
  const list = element("ul", undefined, "issue-list");
  for (const issue of issues) {
    const item = element("li");
    let note = `${issue.repo} #${issue.number}`;
    if (!issue.status) note += " · status could not be checked";
    item.append(
      link(issue.status?.title ?? issue.title, issue.url),
      element("p", note, "note"),
      issueTags({ ...issue, ...issue.status }),
    );
    list.append(item);
  }
  return [list];
}, true);

async function loadSavedUrls() {
  try {
    const { issues } = await getJson("/api/saved");
    issues.forEach((issue) => savedUrls.add(issue.url));
    savedChanged();
  } catch {
    // Without a database nothing can be saved. The Save button explains why.
  }
}

// ---- Health ----

function scoreText(part) {
  return part.score === null ? "too little data" : `${part.score}/100`;
}

function healthNodes(health) {
  const { replies, newcomers, activity } = health;
  const nodes = [
    element("p", health.score === null ? "Too little data for a score" : scoreText(health), "score"),
  ];
  if (health.archived) {
    nodes.push(element("p", "This project is archived and no longer accepts contributions."));
  }

  let wait = "";
  if (replies.median_reply_days !== null) {
    wait = `, with a typical wait of ${count(replies.median_reply_days, "day")}`;
  } else if (replies.score !== null) {
    wait = ", so at least half got none";
  }
  const lastCommit = activity.last_commit_at
    ? `Last commit ${formatDate(activity.last_commit_at)}.`
    : "No commits yet.";

  const parts = element("dl", undefined, "parts");
  const addPart = (title, part, text) =>
    parts.append(element("dt", `${title}: ${scoreText(part)}`), element("dd", text));
  addPart(
    "Maintainer replies",
    replies,
    `${replies.issues_replied} of ${replies.issues_checked} sampled issues got a reply${wait}.`,
  );
  addPart(
    "Newcomers' pull requests",
    newcomers,
    `${newcomers.pulls_merged} of ${newcomers.pulls_checked} sampled closed pull requests were merged.`,
  );
  addPart(
    "Recent activity",
    activity,
    `${count(activity.commits_last_90_days, "commit")} in the last 90 days. ${lastCommit}`,
  );
  nodes.push(parts, element("p", `Checked ${new Date(health.checked_at).toLocaleString()}`, "note"));
  return nodes;
}

// ---- Start ----

form.addEventListener("submit", (event) => {
  event.preventDefault();
  search(1);
});

function changePage(page) {
  search(page);
  statusLine.scrollIntoView();
}
previousButton.addEventListener("click", () => changePage(currentPage - 1));
nextButton.addEventListener("click", () => changePage(currentPage + 1));

loadSavedUrls();
search(1);
