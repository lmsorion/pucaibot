// author:AI_orion 镜像管理：上传页签传 FTP，检索页签看已上传包
(function () {
  const drop = document.getElementById("dropZone");
  const input = document.getElementById("fileInput");
  const replaceInput = document.getElementById("replaceInput");
  const replaceMsg = document.getElementById("replaceMsg");
  const replaceBar = document.getElementById("replaceBar");
  const replaceFill = document.getElementById("replaceFill");
  const msg = document.getElementById("uploadMsg");
  const uploadToast = document.getElementById("uploadToast");
  const uploadToastTitle = document.getElementById("uploadToastTitle");
  const uploadToastText = document.getElementById("uploadToastText");
  const uploadToastClose = document.getElementById("uploadToastClose");
  const listEl = document.getElementById("imgList");
  const hint = document.getElementById("storageHint");
  const bar = document.getElementById("progBar");
  const fill = document.getElementById("progFill");
  const filter = document.getElementById("imgFilter");
  const searchBtn = document.getElementById("imgSearchBtn");
  const exportBtn = document.getElementById("imgExportBtn");
  const searchBusy = document.getElementById("imgSearchBusy");
  const searchBusyText = document.getElementById("imgSearchBusyText");
  const tagSelectBox = document.getElementById("imgTagSelects");
  const fieldSelectBox = document.getElementById("imgFieldSelects");
  const filterKindSel = document.getElementById("imgFilterKind");
  const filterValSel = document.getElementById("imgFilterVal");
  const filterAddBtn = document.getElementById("imgFilterAdd");
  const modal = document.getElementById("noteModal");
  const modalMsg = document.getElementById("noteModalMsg");
  let allImages = [];
  let selectedNames = {};
  const BATCH_MAX = 30;
  const PACK_JOB_KEY = "aibot-onsite-pack-job-v1";
  const PACK_WAIT_MS = 2 * 60 * 60 * 1000;
  let packSessionLive = false;
  let imgTotal = 0;
  let imgTotalFiles = 0;
  let imgBackend = "";
  let uploading = false;
  let editingNames = [];
  let editingGuid = "";
  let replacingName = "";
  let pendingFiles = [];
  let uploadToastTimer = 0;
  // author:AI_orion 上传成功后保留说明；相同时间/描述/标签再传则追加到同一条目
  let lastUploadGuid = "";
  let lastUploadFingerprint = "";
  const listPager =
    window.AibotListPager &&
    window.AibotListPager.create({
      rootId: "imgPager",
      pageKeys: false,
      onChange: function () {
        loadImages();
      },
    });
  let listReq = 0;
  let pickReq = 0;
  const OPTION_KEYS = ["项目", "现场版本"];
  const FILTER_FIELD_KEYS = ["项目", "现场版本", "操作人"];
  const NOTE_KEYS = ["项目", "描述", "现场版本", "操作时间"];
  const CHIP_KEYS = ["项目", "现场版本", "操作时间"];
  const LOCKED_TAG = { 操作人: 1 };
  const RESERVED_TAG = {
    日期: 1,
    项目: 1,
    描述: 1,
    现场版本: 1,
    提供人: 1,
    操作时间: 1,
    补充: 1,
    标签: 1,
    tags: 1,
    guid: 1,
    条目: 1,
    条目ID: 1,
  };
  const SUGGEST_TAG_TYPES = ["服务", "问题", "业务"];
  const REQUIRED_FIELDS = ["项目", "现场版本"];
  const REQUIRED_TAGS = ["服务", "业务"];
  const LS_KEY = "aibot-onsite-image-options";
  const LS_HIDDEN_SUGGEST = "aibot-onsite-tag-suggest-hidden";
  let optionCatalog = { 项目: [], 现场版本: [] };
  let tagCatalog = {};
  let formTags = {};
  let editTags = {};
  let filterTags = {};
  let formFields = { 项目: [], 现场版本: [] };
  let editFields = { 项目: [], 现场版本: [] };
  let filterConds = [];
  const MAX_SORT_KEYS = 8;
  let sortKeys = [];

  function setMsg(text, cls) {
    if (!msg) return;
    msg.className = "msg " + (cls || "");
    msg.textContent = text || "";
  }

  function hideUploadToast() {
    if (uploadToastTimer) window.clearTimeout(uploadToastTimer);
    uploadToastTimer = 0;
    if (uploadToast) uploadToast.hidden = true;
  }

  function showUploadToast(okCount, totalCount, hasFailures) {
    // author:AI_orion 上传结果在页面顶部醒目展示，同时保留上传区原有的详细状态。
    if (!uploadToast || !okCount) return;
    if (uploadToastTitle) uploadToastTitle.textContent = hasFailures ? "部分上传成功" : "上传成功";
    if (uploadToastText) {
      uploadToastText.textContent = hasFailures
        ? "成功 " + okCount + " / 共 " + totalCount + "，失败详情请查看上传区域"
        : "已成功上传 " + okCount + " 个镜像文件";
    }
    uploadToast.classList.toggle("partial", !!hasFailures);
    uploadToast.hidden = false;
    if (uploadToastTimer) window.clearTimeout(uploadToastTimer);
    uploadToastTimer = window.setTimeout(hideUploadToast, 5000);
  }

  if (uploadToastClose) uploadToastClose.addEventListener("click", hideUploadToast);

  function setReplaceMsg(text, cls) {
    // author:AI_orion 更换发生在检索页，结果不能写进已经藏起来的上传页签
    if (!replaceMsg) return;
    replaceMsg.className = "msg " + (cls || "");
    replaceMsg.textContent = text || "";
  }

  function setModalMsg(text, cls) {
    if (!modalMsg) return;
    modalMsg.className = "msg " + (cls || "");
    modalMsg.textContent = text || "";
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  const MAX_UPLOAD_NAME = 240;
  const BAD_NAME_CHARS = /[<>:"|?*]/;
  const ARCHIVE_EXTS = [".tar.gz", ".tgz", ".zip", ".tar", ".iso"];
  const COMPOUND_EXTS = [".tar.gz", ".tgz"];

  function allowedName(name) {
    const lower = basenameOf(name).toLowerCase();
    return ARCHIVE_EXTS.some(function (ext) {
      return lower.endsWith(ext);
    });
  }

  function basenameOf(name) {
    return String(name || "")
      .replace(/\\/g, "/")
      .split("/")
      .pop()
      .trim();
  }

  function isReservedUploadName(name) {
    const lower = basenameOf(name).toLowerCase();
    if (!lower) return true;
    if (lower === "_options.json") return true;
    if (lower.endsWith(".note.json")) return true;
    if (lower.endsWith(".uploading") || lower.endsWith(".downloading")) return true;
    return false;
  }

  function sanitizeUploadName(name) {
    const raw = basenameOf(name);
    if (!raw || raw === "." || raw === ".." || raw.indexOf("..") >= 0) {
      throw new Error("文件名无效");
    }
    if (BAD_NAME_CHARS.test(raw) || raw.indexOf("\x00") >= 0) {
      throw new Error("文件名含非法字符");
    }
    if (isReservedUploadName(raw)) {
      throw new Error("文件名与系统保留文件冲突");
    }
    if (!allowedName(raw)) {
      throw new Error("仅支持 zip / tar.gz / tgz / tar / iso");
    }
    if (raw.length > MAX_UPLOAD_NAME) {
      throw new Error("文件名过长");
    }
    return raw;
  }

  function splitUploadNameExt(name) {
    const raw = basenameOf(name) || "file.bin";
    const lower = raw.toLowerCase();
    for (let i = 0; i < COMPOUND_EXTS.length; i++) {
      const suffix = COMPOUND_EXTS[i];
      if (lower.endsWith(suffix)) {
        return { stem: raw.slice(0, raw.length - suffix.length), ext: raw.slice(raw.length - suffix.length) };
      }
    }
    const dot = raw.lastIndexOf(".");
    if (dot <= 0) return { stem: raw, ext: "" };
    return { stem: raw.slice(0, dot), ext: raw.slice(dot) };
  }

  function nextUniqueUploadName(name, used) {
    const raw = basenameOf(name) || "file.bin";
    const parts = splitUploadNameExt(raw);
    let candidate = raw;
    let n = 2;
    while (used[candidate.toLowerCase()]) {
      candidate = parts.stem + "_" + n + parts.ext;
      n += 1;
      if (n > 999) break;
    }
    used[candidate.toLowerCase()] = true;
    return candidate;
  }

  function emptyCatalog() {
    return { 项目: [], 现场版本: [] };
  }

  function sortTagKeys(map) {
    const out = {};
    Object.keys(map || {})
      .sort(function (a, b) {
        return a.localeCompare(b, "zh");
      })
      .forEach(function (k) {
        out[k] = map[k];
      });
    return out;
  }

  function normalizeTagCatalog(raw) {
    const out = {};
    const src = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
    Object.keys(src).forEach(function (kind) {
      const name = String(kind || "").trim();
      if (!name || RESERVED_TAG[name]) return;
      const seen = {};
      const items = [];
      (Array.isArray(src[kind]) ? src[kind] : []).forEach(function (val) {
        const text = String(val || "").trim();
        const low = text.toLowerCase();
        if (!text || seen[low]) return;
        seen[low] = true;
        items.push(text);
      });
      items.sort(function (a, b) {
        return a.localeCompare(b, "zh");
      });
      out[name] = items;
    });
    return sortTagKeys(out);
  }

  function normalizeTagMap(raw) {
    const cat = normalizeTagCatalog(raw);
    Object.keys(cat).forEach(function (k) {
      if (!cat[k].length) delete cat[k];
    });
    return cat;
  }

  function mergeTagCatalog() {
    const kinds = {};
    const values = {};
    const seen = {};
    Array.prototype.slice.call(arguments).forEach(function (raw) {
      const src = normalizeTagCatalog(raw);
      Object.keys(src).forEach(function (kind) {
        const low = kind.toLowerCase();
        if (!kinds[low]) {
          kinds[low] = kind;
          values[low] = [];
          seen[low] = {};
        }
        src[kind].forEach(function (text) {
          const tl = text.toLowerCase();
          if (seen[low][tl]) return;
          seen[low][tl] = true;
          values[low].push(text);
        });
      });
    });
    const out = {};
    Object.keys(kinds)
      .sort()
      .forEach(function (low) {
        out[kinds[low]] = values[low].slice().sort(function (a, b) {
          return a.localeCompare(b, "zh");
        });
      });
    return out;
  }

  function serializeTags(map) {
    return normalizeTagMap(map);
  }

  function cloneTags(raw) {
    const src = normalizeTagMap(raw);
    const out = {};
    Object.keys(src).forEach(function (k) {
      out[k] = src[k].slice();
    });
    return out;
  }

  function tagsFromImages(images) {
    const parts = [];
    (images || []).forEach(function (it) {
      const n = (it && it.note) || {};
      parts.push(n["标签"]);
    });
    return mergeTagCatalog.apply(null, parts);
  }

  function tagKey(note) {
    const tags = normalizeTagMap((note || {})["标签"]);
    return Object.keys(tags)
      .sort(function (a, b) {
        return a.localeCompare(b, "zh");
      })
      .map(function (kind) {
        return (
          kind.toLowerCase() +
          ":" +
          tags[kind]
            .map(function (v) {
              return v.toLowerCase();
            })
            .sort()
            .join(",")
        );
      })
      .join("|");
  }

  function tagBlob(note) {
    const tags = normalizeTagMap((note || {})["标签"]);
    const parts = [];
    Object.keys(tags).forEach(function (kind) {
      parts.push(kind);
      tags[kind].forEach(function (val) {
        parts.push(val);
      });
    });
    return parts.join(" ");
  }

  function tagChipHtml(note) {
    const tags = normalizeTagMap((note || {})["标签"]);
    return Object.keys(tags)
      .map(function (kind) {
        return tags[kind]
          .map(function (val) {
            return (
              '<span class="tag">' +
              escapeHtml(kind) +
              " <b>" +
              escapeHtml(val) +
              "</b></span>"
            );
          })
          .join("");
      })
      .join("");
  }

  function tagStateFor(root) {
    return root && root.id === "editTagPicker" ? editTags : formTags;
  }

  function canonicalTagType(kind) {
    const name = String(kind || "").trim();
    if (!name) return "";
    const hit = Object.keys(tagCatalog || {}).find(function (k) {
      return k.toLowerCase() === name.toLowerCase();
    });
    return hit || name;
  }

  function isOperatorStaffLabel(text) {
    // author:AI_orion 操作人下拉不要纯姓名
    return /^\d{6,}$/.test(String(text || "").trim().split(/\s+/)[0] || "");
  }

  function valuesForType(kind) {
    const name = canonicalTagType(kind);
    const items = ((tagCatalog && tagCatalog[name]) || []).slice();
    if (name === "操作人") {
      return items.filter(isOperatorStaffLabel);
    }
    return items;
  }

  function isLockedTag(kind) {
    // author:AI_orion 操作人由登录账号写入，表单里不让改
    return !!LOCKED_TAG[String(kind || "").trim()];
  }

  function isRequiredTag(kind) {
    const name = String(kind || "").trim();
    return REQUIRED_TAGS.some(function (k) {
      return k.toLowerCase() === name.toLowerCase();
    });
  }

  function isRequiredField(kind) {
    return REQUIRED_FIELDS.indexOf(String(kind || "").trim()) >= 0;
  }

  function isRequiredPick(kind) {
    return isRequiredField(kind) || isRequiredTag(kind);
  }

  function parseFieldValues(raw) {
    // author:AI_orion 项目/现场版本多值：列表或顿号/逗号分隔
    const out = [];
    const seen = {};
    const items = Array.isArray(raw)
      ? raw
      : String(raw || "").split(/[,，、;/|]+/);
    items.forEach(function (item) {
      const text = String(item || "").trim();
      const low = text.toLowerCase();
      if (!text || seen[low]) return;
      seen[low] = true;
      out.push(text);
    });
    return out;
  }

  function formatFieldValues(raw) {
    return parseFieldValues(raw).join("、");
  }

  function missingRequired(fields, tags) {
    const miss = [];
    REQUIRED_FIELDS.forEach(function (k) {
      if (!parseFieldValues((fields || {})[k]).length) miss.push(k);
    });
    const map = normalizeTagMap(tags);
    REQUIRED_TAGS.forEach(function (k) {
      const hit = Object.keys(map).find(function (name) {
        return name.toLowerCase() === k.toLowerCase();
      });
      if (!hit || !(map[hit] || []).length) miss.push(k);
    });
    return miss;
  }

  function rememberTagType(kind) {
    const name = String(kind || "").trim();
    if (!name || RESERVED_TAG[name] || isLockedTag(name)) return "";
    tagCatalog = mergeTagCatalog(tagCatalog, { [name]: [] });
    saveLocalCatalog();
    return name;
  }

  function rememberTagValue(kind, value) {
    const name = rememberTagType(kind);
    const text = String(value || "").trim();
    if (!name || !text) return;
    tagCatalog = mergeTagCatalog(tagCatalog, { [name]: [text] });
    saveLocalCatalog();
  }

  function persistOptionValue(field, value) {
    const key = String(field || "").trim();
    const text = String(value || "").trim();
    if (OPTION_KEYS.indexOf(key) < 0 || !text) return Promise.resolve();
    rememberLocal(key, text);
    return api("/api/onsite/images/options", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ field: key, value: text }),
    })
      .then(function (data) {
        applyCatalog(data.options || {});
      })
      .catch(function () {});
  }

  function dropOptionLocal(field, value) {
    const key = String(field || "").trim();
    const text = String(value || "").toLowerCase();
    if (OPTION_KEYS.indexOf(key) < 0 || !text) return;
    optionCatalog[key] = (optionCatalog[key] || []).filter(function (item) {
      return String(item).toLowerCase() !== text;
    });
    [formFields, editFields].forEach(function (st) {
      if (!st[key]) return;
      st[key] = parseFieldValues(st[key]).filter(function (item) {
        return String(item).toLowerCase() !== text;
      });
    });
    filterConds = filterConds.filter(function (cond) {
      return !(
        cond &&
        cond.field &&
        cond.kind === key &&
        String(cond.value || "").toLowerCase() === text
      );
    });
    saveLocalCatalog();
  }

  function persistDropOption(field, value) {
    dropOptionLocal(field, value);
    return api("/api/onsite/images/options", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "option_delete", field: field, value: value }),
    })
      .then(function (data) {
        applyCatalog(data.options || {});
      })
      .catch(function () {});
  }

  function persistTagType(kind) {
    const name = rememberTagType(kind);
    if (!name) return Promise.resolve();
    return api("/api/onsite/images/options", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "tag_type", type: name }),
    })
      .then(function (data) {
        applyCatalog(data.options || {});
      })
      .catch(function () {});
  }

  function persistTagValue(kind, value) {
    const name = rememberTagType(kind);
    const text = String(value || "").trim();
    if (!name || !text) return Promise.resolve();
    rememberTagValue(name, text);
    return api("/api/onsite/images/options", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "tag_value", type: name, value: text }),
    })
      .then(function (data) {
        applyCatalog(data.options || {});
      })
      .catch(function () {});
  }

  function dropTagValueLocal(kind, value) {
    const name = String(kind || "").trim();
    const text = String(value || "").toLowerCase();
    if (!name || !text) return;
    Object.keys(tagCatalog).forEach(function (k) {
      if (k.toLowerCase() !== name.toLowerCase()) return;
      tagCatalog[k] = (tagCatalog[k] || []).filter(function (item) {
        return String(item).toLowerCase() !== text;
      });
    });
    [formTags, editTags, filterTags].forEach(function (sel) {
      Object.keys(sel).forEach(function (k) {
        if (k.toLowerCase() !== name.toLowerCase()) return;
        sel[k] = (sel[k] || []).filter(function (item) {
          return String(item).toLowerCase() !== text;
        });
      });
    });
    filterConds = filterConds.filter(function (cond) {
      if (!cond || cond.field) return true;
      return (
        canonicalTagType(cond.kind).toLowerCase() !== name.toLowerCase() ||
        String(cond.value || "").toLowerCase() !== text
      );
    });
    saveLocalCatalog();
  }

  function loadHiddenSuggests() {
    try {
      const raw = JSON.parse(localStorage.getItem(LS_HIDDEN_SUGGEST) || "[]");
      if (!Array.isArray(raw)) return [];
      return raw.map(function (item) {
        return String(item || "").trim();
      }).filter(Boolean);
    } catch (_) {
      return [];
    }
  }

  function isHiddenSuggest(kind) {
    const name = String(kind || "").trim().toLowerCase();
    if (!name) return false;
    return loadHiddenSuggests().some(function (item) {
      return item.toLowerCase() === name;
    });
  }

  function hideSuggestType(kind) {
    const name = String(kind || "").trim();
    if (!name || isHiddenSuggest(name)) return;
    const next = loadHiddenSuggests();
    next.push(name);
    try {
      localStorage.setItem(LS_HIDDEN_SUGGEST, JSON.stringify(next));
    } catch (_) {}
  }

  function dropTagTypeLocal(kind) {
    const name = String(kind || "").trim().toLowerCase();
    if (!name) return;
    Object.keys(tagCatalog).forEach(function (k) {
      if (k.toLowerCase() === name) delete tagCatalog[k];
    });
    [formTags, editTags, filterTags].forEach(function (sel) {
      Object.keys(sel).forEach(function (k) {
        if (k.toLowerCase() === name) delete sel[k];
      });
    });
    filterConds = filterConds.filter(function (cond) {
      return !cond || cond.field || canonicalTagType(cond.kind).toLowerCase() !== name;
    });
    hideSuggestType(kind);
    saveLocalCatalog();
  }

  function persistDropTagValue(kind, value) {
    dropTagValueLocal(kind, value);
    return api("/api/onsite/images/options", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "tag_value_delete", type: kind, value: value }),
    })
      .then(function (data) {
        applyCatalog(data.options || {});
      })
      .catch(function () {});
  }

  function persistDropTagType(kind) {
    if (isLockedTag(kind) || isRequiredTag(kind)) return Promise.resolve();
    dropTagTypeLocal(kind);
    return api("/api/onsite/images/options", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "tag_type_delete", type: kind }),
    })
      .then(function (data) {
        applyCatalog(data.options || {});
      })
      .catch(function () {});
  }

  function addSelectedTag(selected, kind, value) {
    const name = canonicalTagType(kind) || rememberTagType(kind);
    const text = String(value || "").trim();
    if (!name || !text) return false;
    if (!selected[name]) selected[name] = [];
    const exists = selected[name].some(function (item) {
      return String(item).toLowerCase() === text.toLowerCase();
    });
    if (exists) return false;
    selected[name].push(text);
    return true;
  }

  function renderTypeSuggest(root) {
    // author:AI_orion 仅渲染「新增类型」旁的快捷芯片，不再维护上方清单
    if (!root) return;
    const suggest = root.querySelector("[data-suggest]");
    if (!suggest) return;
    const kinds = Object.keys(tagCatalog || {});
    const missing = SUGGEST_TAG_TYPES.filter(function (kind) {
      if (isHiddenSuggest(kind)) return false;
      return !kinds.some(function (item) {
        return item.toLowerCase() === kind.toLowerCase();
      });
    });
    suggest.innerHTML = missing.length
      ? '<span class="muted">快捷</span>' +
        missing
          .map(function (kind) {
            return (
              '<span class="tag-chip suggest"><button type="button" class="pick" data-pick-type="' +
              escapeHtml(kind) +
              '">' +
              escapeHtml(kind) +
              '</button><button type="button" class="x" data-hide-suggest="' +
              escapeHtml(kind) +
              '" title="不再提示" aria-label="不再提示">×</button></span>'
            );
          })
          .join("")
      : "";
  }

  function focusTagCombo(kind) {
    const want = String(kind || "").trim().toLowerCase();
    if (!want) return;
    document.querySelectorAll("[data-tag-combo]").forEach(function (wrap) {
      if (String(wrap.getAttribute("data-tag-combo") || "").toLowerCase() !== want) return;
      const root = wrap.closest(".tag-editor");
      if (root) openCombo(wrap, root);
    });
  }

  function emptyFields() {
    return { 项目: [], 现场版本: [] };
  }

  function fieldStateFor(root) {
    return root && root.id === "editTagPicker" ? editFields : formFields;
  }

  function addFieldValue(state, kind, value) {
    if (!state || OPTION_KEYS.indexOf(kind) < 0) return false;
    const text = String(value || "").trim();
    if (!text) return false;
    const cur = parseFieldValues(state[kind]);
    if (
      cur.some(function (item) {
        return String(item).toLowerCase() === text.toLowerCase();
      })
    ) {
      state[kind] = cur;
      return false;
    }
    cur.push(text);
    state[kind] = cur;
    return true;
  }

  function removeFieldValue(state, kind, value) {
    if (!state || OPTION_KEYS.indexOf(kind) < 0) return;
    const text = String(value || "").toLowerCase();
    state[kind] = parseFieldValues(state[kind]).filter(function (item) {
      return String(item).toLowerCase() !== text;
    });
  }

  function pickerCellHtml(kind, chipsHtml, comboAttr, placeholder, opts) {
    opts = opts || {};
    const required = isRequiredPick(kind);
    const drop =
      opts.dropType && !required
        ? '<button type="button" class="kind-x" data-drop-type="' +
          escapeHtml(kind) +
          '" title="删除此类型">×</button>'
        : "";
    const star = required
      ? '<span class="req" title="必选">*</span>'
      : "";
    return (
      '<div class="pick-cell">' +
      '<span class="pick-lab">' +
      escapeHtml(kind) +
      star +
      drop +
      "</span>" +
      '<div class="tag-vals">' +
      chipsHtml +
      '</div><div class="combo" ' +
      comboAttr +
      '="' +
      escapeHtml(kind) +
      '"><input type="text" placeholder="' +
      escapeHtml(placeholder) +
      '" autocomplete="off" /><button type="button" class="combo-caret" tabindex="-1" data-combo-caret aria-label="打开选项"><svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M2.5 4.5L6 8l3.5-3.5"/></svg></button></div></div>'
    );
  }

  function fieldChipsHtml(kind, vals) {
    return parseFieldValues(vals)
      .map(function (val) {
        return (
          '<span class="tag-chip">' +
          escapeHtml(val) +
          '<button type="button" class="x" data-del-field="' +
          escapeHtml(kind) +
          '" data-val="' +
          escapeHtml(val) +
          '" title="取消选择" aria-label="取消选择">×</button></span>'
        );
      })
      .join("");
  }

  function renderTagPicker(root) {
    // author:AI_orion 项目/现场版本与自定义标签同一网格：可筛选下拉，缺项可创建并入库
    if (!root) return;
    const selected = tagStateFor(root);
    const fields = fieldStateFor(root);
    const rows = root.querySelector("[data-rows]");
    if (!rows) return;
    const kinds = {};
    Object.keys(tagCatalog || {}).forEach(function (k) {
      kinds[k] = 1;
    });
    Object.keys(selected || {}).forEach(function (k) {
      if ((selected[k] || []).length) kinds[k] = 1;
    });
    REQUIRED_TAGS.forEach(function (k) {
      kinds[k] = 1;
    });
    const kindList = REQUIRED_TAGS.concat(
      Object.keys(kinds)
        .filter(function (kind) {
          return !isLockedTag(kind) && !isRequiredTag(kind);
        })
        .sort(function (a, b) {
          return a.localeCompare(b, "zh");
        })
    );
    const fieldHtml = OPTION_KEYS.map(function (kind) {
      return pickerCellHtml(
        kind,
        fieldChipsHtml(kind, fields[kind]),
        "data-field-combo",
        "搜索或创建" + kind + "（可多选）"
      );
    }).join("");
    const tagHtml = kindList
      .map(function (kind) {
        const picked = selected[kind] || [];
        const chips = picked
          .map(function (val) {
            return (
              '<span class="tag-chip">' +
              escapeHtml(val) +
              '<button type="button" class="x" data-del-val="' +
              escapeHtml(kind) +
              '" data-val="' +
              escapeHtml(val) +
              '" title="取消选择" aria-label="取消选择">×</button></span>'
            );
          })
          .join("");
        return pickerCellHtml(kind, chips, "data-tag-combo", "搜索或创建" + kind, {
          dropType: !isRequiredTag(kind),
        });
      })
      .join("");
    rows.innerHTML = fieldHtml + tagHtml;
  }

  function comboMainInput(wrap) {
    if (!wrap) return null;
    const nodes = wrap.querySelectorAll("input");
    for (let i = 0; i < nodes.length; i++) {
      if (!nodes[i].hasAttribute("data-combo-search")) return nodes[i];
    }
    return null;
  }

  function comboFilterQuery(wrap, input) {
    const search = wrap && wrap.querySelector("[data-combo-search]");
    const sq = String((search && search.value) || "").trim();
    if (wrap && wrap.hasAttribute("data-filter-combo")) return sq;
    const iq = String((input && input.value) || "").trim();
    return sq || iq;
  }

  function highlightMatch(text, q) {
    const raw = String(text || "");
    const needle = String(q || "").trim();
    if (!needle) return escapeHtml(raw);
    const i = raw.toLowerCase().indexOf(needle.toLowerCase());
    if (i < 0) return escapeHtml(raw);
    return (
      escapeHtml(raw.slice(0, i)) +
      "<mark>" +
      escapeHtml(raw.slice(i, i + needle.length)) +
      "</mark>" +
      escapeHtml(raw.slice(i + needle.length))
    );
  }

  function comboValueItemHtml(val, dropAttr, dropKind, selected, q) {
    // author:AI_orion 下拉项含从选项库删除；与芯片「取消选择」分开
    return (
      '<div class="combo-item' +
      (selected ? " on" : "") +
      '" data-val="' +
      escapeHtml(val) +
      '"><span class="txt">' +
      highlightMatch(val, q) +
      '</span><button type="button" class="x" ' +
      dropAttr +
      '="' +
      escapeHtml(dropKind) +
      '" data-val="' +
      escapeHtml(val) +
      '" title="从选项库删除" aria-label="从选项库删除">×</button></div>'
    );
  }

  function isComboOpen(wrap) {
    const list = wrap && wrap.querySelector(".combo-list");
    return !!(list && !list.hidden);
  }

  function refreshOpenCombo(wrap, root) {
    if (!wrap) return;
    const input = comboMainInput(wrap);
    if (wrap.hasAttribute("data-filter-combo")) {
      renderFilterComboList(wrap);
      return;
    }
    if (!root) return;
    if (wrap.hasAttribute("data-field-combo")) {
      const kind = wrap.getAttribute("data-field-combo") || "";
      renderFieldComboList(wrap, kind, input, fieldStateFor(root)[kind] || []);
      return;
    }
    renderTagComboList(wrap, wrap.getAttribute("data-tag-combo") || "", input, tagStateFor(root));
  }

  function ensureComboList(wrap, root) {
    let list = wrap.querySelector(".combo-list");
    if (list) return list;
    list = document.createElement("div");
    list.className = "combo-list";
    list.innerHTML =
      '<div class="combo-search"><input type="search" data-combo-search placeholder="搜索选项…" autocomplete="off" /><span class="combo-count" data-combo-count></span></div><div class="combo-items" data-combo-items></div>';
    wrap.appendChild(list);
    const search = list.querySelector("[data-combo-search]");
    search.addEventListener("input", function () {
      refreshOpenCombo(wrap, root);
    });
    search.addEventListener("compositionend", function () {
      refreshOpenCombo(wrap, root);
    });
    search.addEventListener("mousedown", function (ev) {
      ev.stopPropagation();
    });
    search.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        closeAllCombos();
        return;
      }
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      commitComboQuery(wrap, root, search.value);
    });
    const main = comboMainInput(wrap);
    if (
      main &&
      !wrap.hasAttribute("data-filter-combo") &&
      !String(search.value || "").trim()
    ) {
      search.value = String(main.value || "").trim();
    }
    return list;
  }

  function fillComboItems(wrap, root, itemsHtml, matchedLen, allLen, q) {
    const list = ensureComboList(wrap, root);
    const box = list.querySelector("[data-combo-items]");
    const count = list.querySelector("[data-combo-count]");
    if (box) box.innerHTML = itemsHtml;
    if (count) count.textContent = allLen ? matchedLen + "/" + allLen : "";
    list.hidden = false;
    return list;
  }

  function commitComboQuery(wrap, root, raw) {
    const q = String(raw || "").trim();
    if (!q || !wrap) return;
    if (wrap.hasAttribute("data-filter-combo")) {
      const kind = String((filterKindSel && filterKindSel.value) || "").trim();
      const all = kind ? valuesForFilterKind(kind) : [];
      const exact = all.filter(function (item) {
        return String(item).toLowerCase() === q.toLowerCase();
      })[0];
      const first = all.filter(function (item) {
        return String(item).toLowerCase().indexOf(q.toLowerCase()) >= 0;
      })[0];
      const input = comboMainInput(wrap);
      if (input) input.value = exact || first || "";
      const search = wrap.querySelector("[data-combo-search]");
      if (search) search.value = "";
      closeAllCombos();
      return;
    }
    if (!root) return;
    const input = comboMainInput(wrap);
    if (wrap.hasAttribute("data-field-combo")) {
      const kind = wrap.getAttribute("data-field-combo") || "";
      const exact = optionsFor(kind).some(function (item) {
        return item.toLowerCase() === q.toLowerCase();
      });
      addFieldValue(fieldStateFor(root), kind, q);
      if (!exact) persistOptionValue(kind, q);
    } else {
      const kind = wrap.getAttribute("data-tag-combo") || "";
      const selected = tagStateFor(root);
      const exact = valuesForType(kind).some(function (item) {
        return item.toLowerCase() === q.toLowerCase();
      });
      addSelectedTag(selected, kind, q);
      if (!exact) persistTagValue(kind, q);
    }
    if (input) input.value = "";
    const search = wrap.querySelector("[data-combo-search]");
    if (search) search.value = "";
    closeAllCombos();
    renderTagPicker(root);
  }

  function openCombo(wrap, root) {
    if (!wrap) return;
    const input = comboMainInput(wrap);
    if (!input) return;
    const wasOpen = isComboOpen(wrap);
    closeAllCombos();
    if (wasOpen) return;
    refreshOpenCombo(wrap, root || wrap);
    const search = wrap.querySelector("[data-combo-search]");
    if (search) {
      if (wrap.hasAttribute("data-filter-combo")) search.value = "";
      else if (!String(search.value || "").trim()) search.value = String(input.value || "").trim();
      if (wrap.hasAttribute("data-filter-combo")) renderFilterComboList(wrap);
      search.focus();
      return;
    }
    input.focus();
  }

  function renderTagComboList(wrap, kind, input, selected) {
    const root = wrap.closest(".tag-editor");
    const q = comboFilterQuery(wrap, input);
    const name = canonicalTagType(kind);
    const picked = (selected && selected[name]) || [];
    const all = valuesForType(name);
    const matched = all.filter(function (item) {
      return !q || item.toLowerCase().indexOf(q.toLowerCase()) >= 0;
    });
    const exact = all.some(function (item) {
      return item.toLowerCase() === q.toLowerCase();
    });
    const html = [];
    if (!matched.length && !q) {
      html.push('<div class="combo-item muted">暂无选项，输入后点「创建」或按回车</div>');
    } else if (!matched.length && q) {
      html.push('<div class="combo-item muted">无匹配「' + escapeHtml(q) + '」</div>');
    }
    matched.forEach(function (item) {
      const on = picked.some(function (val) {
        return String(val).toLowerCase() === String(item).toLowerCase();
      });
      html.push(comboValueItemHtml(item, "data-drop-catalog-val", name, on, q));
    });
    if (q && !exact) {
      html.push(
        '<div class="combo-item add" data-add="' +
          escapeHtml(q) +
          '">创建「' +
          escapeHtml(q) +
          "」</div>"
      );
    }
    fillComboItems(wrap, root, html.join(""), matched.length, all.length, q);
  }

  function renderFieldComboList(wrap, kind, input, selectedVals) {
    const root = wrap.closest(".tag-editor");
    const q = comboFilterQuery(wrap, input);
    const picked = parseFieldValues(selectedVals);
    const all = optionsFor(kind);
    const matched = all.filter(function (item) {
      return !q || item.toLowerCase().indexOf(q.toLowerCase()) >= 0;
    });
    const exact = all.some(function (item) {
      return item.toLowerCase() === q.toLowerCase();
    });
    const html = [];
    if (!matched.length && !q) {
      html.push('<div class="combo-item muted">暂无选项，输入后点「创建」或按回车</div>');
    } else if (!matched.length && q) {
      html.push('<div class="combo-item muted">无匹配「' + escapeHtml(q) + '」</div>');
    }
    matched.forEach(function (item) {
      const on = picked.some(function (val) {
        return String(val).toLowerCase() === String(item).toLowerCase();
      });
      html.push(comboValueItemHtml(item, "data-drop-opt", kind, on, q));
    });
    if (q && !exact) {
      html.push(
        '<div class="combo-item add" data-add="' +
          escapeHtml(q) +
          '">创建「' +
          escapeHtml(q) +
          "」</div>"
      );
    }
    fillComboItems(wrap, root, html.join(""), matched.length, all.length, q);
  }

  function catalogFilterDims() {
    // author:AI_orion 检索：项目/现场版本/操作人在前，其余跟标签清单走
    const dims = [];
    const seen = {};
    FILTER_FIELD_KEYS.forEach(function (kind) {
      seen[kind] = 1;
      const values =
        kind === "操作人" ? valuesForType("操作人") : optionCatalog[kind] || [];
      dims.push({ kind: kind, values: values, field: true });
    });
    Object.keys(tagCatalog || {})
      .sort(function (a, b) {
        return a.localeCompare(b, "zh");
      })
      .forEach(function (kind) {
        if (seen[kind]) return;
        seen[kind] = 1;
        dims.push({ kind: kind, values: valuesForType(kind), field: false });
      });
    return dims;
  }

  function valuesForFilterKind(kind) {
    const hit = catalogFilterDims().filter(function (d) {
      return d.kind === kind;
    })[0];
    return hit ? hit.values.slice() : [];
  }

  function isFilterField(kind) {
    return FILTER_FIELD_KEYS.indexOf(kind) >= 0;
  }

  function collectFilterTags() {
    const out = {};
    filterConds.forEach(function (cond) {
      if (!cond || cond.field) return;
      const kind = canonicalTagType(cond.kind);
      const val = String(cond.value || "").trim();
      if (!kind || !val) return;
      if (!out[kind]) out[kind] = [];
      if (
        !out[kind].some(function (item) {
          return String(item).toLowerCase() === val.toLowerCase();
        })
      ) {
        out[kind].push(val);
      }
    });
    filterTags = out;
    return out;
  }

  const FIELD_QUERY = { 项目: "project", 现场版本: "site_version", 操作人: "operator" };

  function collectDateRange() {
    const fromEl = document.getElementById("imgDateFrom");
    const toEl = document.getElementById("imgDateTo");
    return {
      from: fromEl ? String(fromEl.value || "").trim() : "",
      to: toEl ? String(toEl.value || "").trim() : "",
    };
  }

  function collectFieldFilters() {
    const grouped = {};
    filterConds.forEach(function (cond) {
      if (!cond || !cond.field) return;
      const kind = String(cond.kind || "").trim();
      const val = String(cond.value || "").trim();
      if (!isFilterField(kind) || !val) return;
      if (!grouped[kind]) grouped[kind] = [];
      if (
        !grouped[kind].some(function (item) {
          return String(item).toLowerCase() === val.toLowerCase();
        })
      ) {
        grouped[kind].push(val);
      }
    });
    const out = {};
    Object.keys(grouped).forEach(function (kind) {
      out[kind] = grouped[kind].slice();
    });
    return out;
  }

  function renderFilterChips() {
    if (!tagSelectBox) return;
    if (!filterConds.length) {
      tagSelectBox.innerHTML = "";
      return;
    }
    tagSelectBox.innerHTML = filterConds
      .map(function (cond, idx) {
        return (
          '<span class="tag-chip catalog">' +
          escapeHtml(cond.kind) +
          " <b>" +
          escapeHtml(cond.value) +
          '</b><button type="button" class="x" data-drop-filter="' +
          idx +
          '" title="去掉条件" aria-label="去掉条件">×</button></span>'
        );
      })
      .join("");
  }

  function renderFilterKindSelect() {
    if (!filterKindSel) return;
    const prev = String(filterKindSel.value || "").trim();
    const dims = catalogFilterDims();
    filterKindSel.innerHTML =
      '<option value="">请选择</option>' +
      dims
        .map(function (d) {
          const hit = d.kind === prev;
          return (
            '<option value="' +
            escapeHtml(d.kind) +
            '"' +
            (hit ? " selected" : "") +
            ">" +
            escapeHtml(d.kind) +
            "</option>"
          );
        })
        .join("");
  }

  function renderFilterValSelect() {
    const wrap = document.getElementById("imgFilterValCombo");
    const kind = String((filterKindSel && filterKindSel.value) || "").trim();
    if (filterValSel) {
      filterValSel.disabled = !kind;
      filterValSel.placeholder = kind ? "搜索或选择取值" : "请先选择类型";
      if (!kind) filterValSel.value = "";
    }
    if (wrap) wrap.classList.toggle("off", !kind);
    if (wrap && isComboOpen(wrap)) renderFilterComboList(wrap);
  }

  function renderFilterComboList(wrap) {
    // author:AI_orion 检索取值下拉跟上传一样可搜索，不创建、不删选项库
    if (!wrap) return;
    const kind = String((filterKindSel && filterKindSel.value) || "").trim();
    const input = comboMainInput(wrap);
    const q = comboFilterQuery(wrap, input);
    const picked = String((input && input.value) || "").trim();
    const all = kind ? valuesForFilterKind(kind) : [];
    const matched = all.filter(function (item) {
      return !q || String(item).toLowerCase().indexOf(q.toLowerCase()) >= 0;
    });
    const html = [];
    if (!kind) {
      html.push('<div class="combo-item muted">请先选择类型</div>');
    } else if (!all.length) {
      html.push('<div class="combo-item muted">暂无取值</div>');
    } else if (!matched.length) {
      html.push('<div class="combo-item muted">无匹配「' + escapeHtml(q) + '」</div>');
    }
    matched.forEach(function (item) {
      const on = picked.toLowerCase() === String(item).toLowerCase();
      html.push(
        '<div class="combo-item' +
          (on ? " on" : "") +
          '" data-filter-val="' +
          escapeHtml(item) +
          '"><span class="txt">' +
          highlightMatch(item, q) +
          "</span></div>"
      );
    });
    fillComboItems(wrap, wrap, html.join(""), matched.length, all.length, q);
  }

  function renderCatalogFilter() {
    renderFilterKindSelect();
    renderFilterValSelect();
    renderFilterChips();
    renderSortSelects();
  }

  function sortFieldChoices(skip) {
    // author:AI_orion 排序芯片候选：固定字段 + 当前标签类型，已加入的不重复
    const seen = {};
    (skip || []).forEach(function (k) {
      const low = String(k || "").trim().toLowerCase();
      if (low) seen[low] = 1;
    });
    const out = [];
    function add(name) {
      const text = String(name || "").trim();
      if (!text || text === "操作时间") return;
      const low = text.toLowerCase();
      if (seen[low]) return;
      seen[low] = 1;
      out.push(text);
    }
    add("项目");
    add("现场版本");
    add("描述");
    add("文件名");
    catalogFilterDims().forEach(function (d) {
      add(d.kind);
    });
    return out;
  }

  function collectSortKeys() {
    return sortKeys.slice();
  }

  function renderSortChips() {
    const box = document.getElementById("imgSortChips");
    if (!box) return;
    box.innerHTML = sortKeys
      .map(function (name, idx) {
        return (
          '<span class="tag-chip catalog">' +
          "<b>" +
          (idx + 1) +
          "</b> " +
          escapeHtml(name) +
          '<button type="button" class="x" data-drop-sort="' +
          idx +
          '" title="去掉排序" aria-label="去掉排序">×</button></span>'
        );
      })
      .join("");
  }

  function renderSortSelects() {
    const el = document.getElementById("imgSortField");
    const addBtn = document.getElementById("imgSortAdd");
    const choices = sortFieldChoices(sortKeys);
    const atMax = sortKeys.length >= MAX_SORT_KEYS;
    if (el) {
      const prev = String(el.value || "").trim();
      const keep = !atMax && choices.some(function (n) { return n === prev; }) ? prev : "";
      el.disabled = atMax || !choices.length;
      el.innerHTML =
        '<option value="">' +
        (atMax ? "已达上限" : choices.length ? "请选择" : "已全部加入") +
        "</option>" +
        (atMax
          ? ""
          : choices
              .map(function (name) {
                return (
                  '<option value="' +
                  escapeHtml(name) +
                  '"' +
                  (name === keep ? " selected" : "") +
                  ">" +
                  escapeHtml(name) +
                  "</option>"
                );
              })
              .join(""));
    }
    if (addBtn) addBtn.disabled = atMax || !choices.length;
    renderSortChips();
  }

  function addSortKey() {
    const el = document.getElementById("imgSortField");
    const val = el ? String(el.value || "").trim() : "";
    if (!val || sortKeys.length >= MAX_SORT_KEYS) return;
    if (
      sortKeys.some(function (k) {
        return k.toLowerCase() === val.toLowerCase();
      })
    ) {
      return;
    }
    sortKeys.push(val);
    renderSortSelects();
    runImageSearch();
  }

  function dropSortKey(idx) {
    const i = parseInt(idx, 10);
    if (isNaN(i) || i < 0 || i >= sortKeys.length) return;
    sortKeys.splice(i, 1);
    renderSortSelects();
    runImageSearch();
  }

  function addFilterCond() {
    const kind = String((filterKindSel && filterKindSel.value) || "").trim();
    const val = String((filterValSel && filterValSel.value) || "").trim();
    if (!kind || !val) return;
    const field = isFilterField(kind);
    const multiField = OPTION_KEYS.indexOf(kind) >= 0;
    if (field && !multiField) {
      filterConds = filterConds.filter(function (cond) {
        return !(cond.field && cond.kind === kind);
      });
    } else {
      const exists = filterConds.some(function (cond) {
        return (
          String(cond.kind || "").toLowerCase() === kind.toLowerCase() &&
          String(cond.value).toLowerCase() === val.toLowerCase()
        );
      });
      if (exists) return;
    }
    filterConds.push({ kind: kind, value: val, field: field });
    renderFilterChips();
    if (filterValSel) filterValSel.value = "";
  }

  function dropFilterCond(idx) {
    const i = parseInt(idx, 10);
    if (isNaN(i) || i < 0 || i >= filterConds.length) return;
    filterConds.splice(i, 1);
    renderFilterChips();
  }

  function renderAllTagEditors() {
    renderTypeSuggest(document.getElementById("noteTagPicker"));
    renderTypeSuggest(document.getElementById("editTagPicker"));
    renderTagPicker(document.getElementById("noteTagPicker"));
    renderTagPicker(document.getElementById("editTagPicker"));
    renderCatalogFilter();
  }

  function bindTagManager(root) {
    if (!root || root.getAttribute("data-mgr-bound")) return;
    root.setAttribute("data-mgr-bound", "1");
    function afterTypeChange(name) {
      renderAllTagEditors();
      if (name) focusTagCombo(name);
    }
    root.addEventListener("click", function (ev) {
      const btn = ev.target && ev.target.closest
        ? ev.target.closest("[data-add-type],[data-pick-type],[data-drop-type],[data-hide-suggest]")
        : null;
      if (!btn || !root.contains(btn)) return;
      ev.preventDefault();
      ev.stopPropagation();
      if (btn.hasAttribute("data-hide-suggest")) {
        hideSuggestType(btn.getAttribute("data-hide-suggest") || "");
        renderTypeSuggest(root);
        return;
      }
      if (btn.hasAttribute("data-add-type") || btn.hasAttribute("data-pick-type")) {
        const input = root.querySelector("[data-new-type]");
        const kind = btn.getAttribute("data-pick-type") || ((input && input.value) || "");
        const name = rememberTagType(kind);
        if (!name) return;
        if (input) input.value = "";
        persistTagType(name).then(function () {
          afterTypeChange(name);
        });
        afterTypeChange(name);
        return;
      }
      if (btn.hasAttribute("data-drop-type")) {
        const kind = btn.getAttribute("data-drop-type") || "";
        if (!kind || isRequiredTag(kind) || isLockedTag(kind)) return;
        if (!window.confirm("删除类型「" + kind + "」？已保存镜像上的标签不会自动改。")) {
          return;
        }
        persistDropTagType(kind).then(function () {
          renderAllTagEditors();
        });
        renderAllTagEditors();
      }
    });
    root.addEventListener("keydown", function (ev) {
      if (ev.key !== "Enter") return;
      const t = ev.target;
      if (!t || !t.getAttribute || !t.hasAttribute("data-new-type")) return;
      ev.preventDefault();
      const name = rememberTagType(t.value);
      if (!name) return;
      t.value = "";
      persistTagType(name).then(function () {
        afterTypeChange(name);
      });
      afterTypeChange(name);
    });
  }

  function bindTagPicker(root) {
    if (!root || root.getAttribute("data-picker-bound")) return;
    root.setAttribute("data-picker-bound", "1");
    root.addEventListener("click", function (ev) {
      const caret = ev.target && ev.target.closest ? ev.target.closest("[data-combo-caret]") : null;
      if (caret && root.contains(caret)) {
        ev.preventDefault();
        openCombo(caret.closest(".combo"), root);
        return;
      }
      const fieldBtn = ev.target && ev.target.closest ? ev.target.closest("[data-del-field]") : null;
      if (fieldBtn && root.contains(fieldBtn)) {
        ev.preventDefault();
        removeFieldValue(
          fieldStateFor(root),
          fieldBtn.getAttribute("data-del-field") || "",
          fieldBtn.getAttribute("data-val") || ""
        );
        renderTagPicker(root);
        return;
      }
      const btn = ev.target && ev.target.closest ? ev.target.closest("[data-del-val]") : null;
      if (btn && root.contains(btn)) {
        ev.preventDefault();
        const selected = tagStateFor(root);
        const kind = canonicalTagType(btn.getAttribute("data-del-val") || "");
        const text = (btn.getAttribute("data-val") || "").toLowerCase();
        if (selected[kind]) {
          selected[kind] = selected[kind].filter(function (item) {
            return String(item).toLowerCase() !== text;
          });
        }
        renderTagPicker(root);
        return;
      }
      const chip = ev.target && ev.target.closest ? ev.target.closest(".tag-chip") : null;
      if (chip && root.contains(chip) && !(ev.target.closest && ev.target.closest(".x"))) {
        const cell = chip.closest(".pick-cell");
        openCombo(cell && cell.querySelector(".combo"), root);
      }
    });
    root.addEventListener("focusin", function (ev) {
      const fieldWrap = ev.target && ev.target.closest ? ev.target.closest("[data-field-combo]") : null;
      if (fieldWrap && root.contains(fieldWrap)) {
        const input = comboMainInput(fieldWrap);
        if (ev.target !== input) return;
        const search = fieldWrap.querySelector("[data-combo-search]");
        if (search) search.value = String((input && input.value) || "");
        const kind = fieldWrap.getAttribute("data-field-combo") || "";
        renderFieldComboList(fieldWrap, kind, input, fieldStateFor(root)[kind] || []);
        return;
      }
      const wrap = ev.target && ev.target.closest ? ev.target.closest("[data-tag-combo]") : null;
      if (!wrap || !root.contains(wrap)) return;
      const input = comboMainInput(wrap);
      if (ev.target !== input) return;
      const search = wrap.querySelector("[data-combo-search]");
      if (search) search.value = String((input && input.value) || "");
      renderTagComboList(wrap, wrap.getAttribute("data-tag-combo") || "", input, tagStateFor(root));
    });
    function refreshComboFromMain(wrap, input) {
      const search = wrap.querySelector("[data-combo-search]");
      if (search) search.value = String((input && input.value) || "");
      if (wrap.hasAttribute("data-field-combo")) {
        const kind = wrap.getAttribute("data-field-combo") || "";
        renderFieldComboList(wrap, kind, input, fieldStateFor(root)[kind] || []);
      } else {
        renderTagComboList(wrap, wrap.getAttribute("data-tag-combo") || "", input, tagStateFor(root));
      }
    }
    root.addEventListener("input", function (ev) {
      const fieldWrap = ev.target && ev.target.closest ? ev.target.closest("[data-field-combo]") : null;
      if (fieldWrap && root.contains(fieldWrap) && ev.target === comboMainInput(fieldWrap)) {
        refreshComboFromMain(fieldWrap, ev.target);
        return;
      }
      const wrap = ev.target && ev.target.closest ? ev.target.closest("[data-tag-combo]") : null;
      if (!wrap || !root.contains(wrap) || ev.target !== comboMainInput(wrap)) return;
      refreshComboFromMain(wrap, ev.target);
    });
    root.addEventListener("compositionend", function (ev) {
      const wrap = ev.target && ev.target.closest
        ? ev.target.closest("[data-field-combo],[data-tag-combo]")
        : null;
      if (!wrap || !root.contains(wrap) || ev.target !== comboMainInput(wrap)) return;
      refreshComboFromMain(wrap, ev.target);
    });
    root.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        closeAllCombos();
        return;
      }
      if (ev.key !== "Enter") return;
      if (ev.target && ev.target.getAttribute && ev.target.hasAttribute("data-combo-search")) return;
      const fieldWrap = ev.target && ev.target.closest ? ev.target.closest("[data-field-combo]") : null;
      if (fieldWrap && root.contains(fieldWrap)) {
        const input = comboMainInput(fieldWrap);
        if (ev.target !== input) return;
        ev.preventDefault();
        commitComboQuery(fieldWrap, root, input.value);
        return;
      }
      const wrap = ev.target && ev.target.closest ? ev.target.closest("[data-tag-combo]") : null;
      if (!wrap || !root.contains(wrap)) return;
      const input = comboMainInput(wrap);
      if (ev.target !== input) return;
      ev.preventDefault();
      commitComboQuery(wrap, root, input.value);
    });
    root.addEventListener("mousedown", function (ev) {
      const dropBtn = ev.target && ev.target.closest
        ? ev.target.closest("[data-drop-opt],[data-drop-catalog-val]")
        : null;
      if (dropBtn && root.contains(dropBtn)) {
        ev.preventDefault();
        ev.stopPropagation();
        const text = dropBtn.getAttribute("data-val") || "";
        if (!text) return;
        if (!window.confirm("从选项库删除「" + text + "」？已保存镜像上的该取值不会自动改。")) {
          return;
        }
        if (dropBtn.hasAttribute("data-drop-opt")) {
          persistDropOption(dropBtn.getAttribute("data-drop-opt") || "", text).then(function () {
            renderAllTagEditors();
          });
        } else {
          persistDropTagValue(dropBtn.getAttribute("data-drop-catalog-val") || "", text).then(function () {
            renderAllTagEditors();
          });
        }
        renderAllTagEditors();
        return;
      }
      const item = ev.target && ev.target.closest ? ev.target.closest(".combo-item") : null;
      if (!item || !root.contains(item) || item.classList.contains("muted")) return;
      ev.preventDefault();
      const fieldWrap = item.closest("[data-field-combo]");
      if (fieldWrap) {
        const kind = fieldWrap.getAttribute("data-field-combo") || "";
        const input = comboMainInput(fieldWrap);
        const text = item.getAttribute("data-val") || item.getAttribute("data-add") || "";
        if (!text) return;
        addFieldValue(fieldStateFor(root), kind, text);
        if (item.hasAttribute("data-add")) persistOptionValue(kind, text);
        if (input) input.value = "";
        closeAllCombos();
        renderTagPicker(root);
        return;
      }
      const wrap = item.closest("[data-tag-combo]");
      if (!wrap) return;
      const kind = wrap.getAttribute("data-tag-combo") || "";
      const input = comboMainInput(wrap);
      const selected = tagStateFor(root);
      const text = item.getAttribute("data-val") || item.getAttribute("data-add") || "";
      if (!text) return;
      addSelectedTag(selected, kind, text);
      if (item.hasAttribute("data-add")) persistTagValue(kind, text);
      if (input) input.value = "";
      closeAllCombos();
      renderTagPicker(root);
    });
  }

  function normalizeCatalog(raw) {
    const out = emptyCatalog();
    const src = raw && typeof raw === "object" ? raw : {};
    OPTION_KEYS.forEach(function (key) {
      const seen = {};
      (src[key] || []).forEach(function (val) {
        const text = String(val || "").trim();
        const low = text.toLowerCase();
        if (!text || seen[low]) return;
        seen[low] = true;
        out[key].push(text);
      });
      out[key].sort(function (a, b) {
        return a.localeCompare(b, "zh");
      });
    });
    return out;
  }

  function mergeCatalog() {
    const merged = emptyCatalog();
    const seen = { 项目: {}, 现场版本: {} };
    Array.prototype.slice.call(arguments).forEach(function (cat) {
      const src = normalizeCatalog(cat);
      OPTION_KEYS.forEach(function (key) {
        src[key].forEach(function (text) {
          const low = text.toLowerCase();
          if (seen[key][low]) return;
          seen[key][low] = true;
          merged[key].push(text);
        });
      });
    });
    return normalizeCatalog(merged);
  }

  function catalogFromImages(images) {
    const cat = emptyCatalog();
    (images || []).forEach(function (it) {
      const n = (it && it.note) || {};
      OPTION_KEYS.forEach(function (key) {
        parseFieldValues(n[key]).forEach(function (text) {
          cat[key].push(text);
        });
      });
    });
    return normalizeCatalog(cat);
  }

  function loadLocalStore() {
    try {
      return JSON.parse(localStorage.getItem(LS_KEY) || "{}") || {};
    } catch (_) {
      return {};
    }
  }

  function loadLocalCatalog() {
    return normalizeCatalog(loadLocalStore());
  }

  function loadLocalTags() {
    return normalizeTagCatalog(loadLocalStore().tags);
  }

  function saveLocalCatalog() {
    try {
      const payload = Object.assign({}, optionCatalog, { tags: tagCatalog });
      localStorage.setItem(LS_KEY, JSON.stringify(payload));
    } catch (_) {}
  }

  function rememberLocal(field, value) {
    const text = String(value || "").trim();
    if (!text || OPTION_KEYS.indexOf(field) < 0) return;
    optionCatalog = mergeCatalog(optionCatalog, { [field]: [text] });
    saveLocalCatalog();
  }

  function applyCatalog(extra) {
    const src = extra || {};
    const fromServer = OPTION_KEYS.some(function (key) {
      return Object.prototype.hasOwnProperty.call(src, key);
    });
    optionCatalog = mergeCatalog(
      fromServer ? src : loadLocalCatalog(),
      fromServer ? {} : src,
      catalogFromImages(allImages)
    );
    if (Object.prototype.hasOwnProperty.call(src, "tags")) {
      tagCatalog = mergeTagCatalog(src.tags, tagsFromImages(allImages));
    } else {
      tagCatalog = mergeTagCatalog(loadLocalTags(), tagsFromImages(allImages));
    }
    if (tagCatalog["操作人"]) {
      tagCatalog["操作人"] = tagCatalog["操作人"].filter(isOperatorStaffLabel);
    }
    saveLocalCatalog();
    renderAllTagEditors();
  }

  function optionsFor(field) {
    return (optionCatalog[field] || []).slice();
  }

  function closeAllCombos(except) {
    document.querySelectorAll(".combo-list").forEach(function (list) {
      if (list !== except) list.hidden = true;
    });
  }

  function bindFilterValCombo() {
    const wrap = document.getElementById("imgFilterValCombo");
    if (!wrap || wrap.getAttribute("data-filter-combo-bound")) return;
    wrap.setAttribute("data-filter-combo-bound", "1");
    wrap.addEventListener("click", function (ev) {
      const item = ev.target && ev.target.closest ? ev.target.closest("[data-filter-val]") : null;
      if (item && wrap.contains(item)) {
        ev.preventDefault();
        const input = comboMainInput(wrap);
        if (input) input.value = item.getAttribute("data-filter-val") || "";
        closeAllCombos();
        return;
      }
      const caret = ev.target && ev.target.closest ? ev.target.closest("[data-combo-caret]") : null;
      if (caret && wrap.contains(caret)) {
        ev.preventDefault();
        if (!filterKindSel || !filterKindSel.value) return;
        openCombo(wrap, wrap);
      }
    });
    wrap.addEventListener("focusin", function (ev) {
      const input = comboMainInput(wrap);
      if (ev.target !== input || input.disabled) return;
      const search = wrap.querySelector("[data-combo-search]");
      if (search) search.value = "";
      renderFilterComboList(wrap);
    });
    wrap.addEventListener("input", function (ev) {
      if (ev.target !== comboMainInput(wrap)) return;
      const search = wrap.querySelector("[data-combo-search]");
      if (search) search.value = String(ev.target.value || "");
      renderFilterComboList(wrap);
    });
    wrap.addEventListener("compositionend", function (ev) {
      if (ev.target !== comboMainInput(wrap)) return;
      const search = wrap.querySelector("[data-combo-search]");
      if (search) search.value = String(ev.target.value || "");
      renderFilterComboList(wrap);
    });
  }

  function bindComboDismiss() {
    document.addEventListener("mousedown", function (ev) {
      if (ev.target && ev.target.closest && ev.target.closest(".combo")) return;
      closeAllCombos();
    });
  }

  function noteOpTime(note) {
    const n = note || {};
    return String(n["操作时间"] || "").trim();
  }

  function toDatetimeLocal(raw) {
    const text = String(raw || "").trim().replace("T", " ");
    const m = text.match(
      /(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:\s+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?/
    );
    if (!m) return "";
    function pad(n) {
      return String(n).padStart(2, "0");
    }
    return (
      m[1] +
      "-" +
      pad(m[2]) +
      "-" +
      pad(m[3]) +
      "T" +
      pad(m[4] || "0") +
      ":" +
      pad(m[5] || "0")
    );
  }

  function fromDatetimeLocal(raw) {
    const text = String(raw || "").trim();
    if (!text) return "";
    const m = text.match(/(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/);
    if (!m) return text.replace("T", " ");
    return m[1] + "-" + m[2] + "-" + m[3] + " " + m[4] + ":" + m[5] + ":" + (m[6] || "00");
  }

  function nowOpTimeStamp() {
    const d = new Date();
    const p = function (n) {
      return String(n).padStart(2, "0");
    };
    return (
      d.getFullYear() +
      "-" +
      p(d.getMonth() + 1) +
      "-" +
      p(d.getDate()) +
      " " +
      p(d.getHours()) +
      ":" +
      p(d.getMinutes()) +
      ":" +
      p(d.getSeconds())
    );
  }

  var _guidLastMs = -1;
  var _guidSeq = 0;
  var _guidWorker =
    typeof crypto !== "undefined" && crypto.getRandomValues
      ? crypto.getRandomValues(new Uint16Array(1))[0] & 1023
      : Math.floor(Math.random() * 1024);

  function _b36pad(n, w) {
    var s = Math.floor(Math.max(0, Number(n) || 0)).toString(36);
    while (s.length < w) s = "0" + s;
    return s.slice(-w);
  }

  function _rand36(len) {
    var out = "";
    var i;
    if (typeof crypto !== "undefined" && crypto.getRandomValues) {
      var buf = new Uint8Array(len);
      crypto.getRandomValues(buf);
      for (i = 0; i < len; i++) out += (buf[i] % 36).toString(36);
    } else {
      for (i = 0; i < len; i++) out += Math.floor(Math.random() * 36).toString(36);
    }
    return out;
  }

  function newEntryGuid() {
    // author:AI_orion 20 位雪花：10 位毫秒时间 + 3 位进程 + 3 位序列 + 4 位随机
    var ts = Date.now();
    if (ts < _guidLastMs) ts = _guidLastMs;
    if (ts === _guidLastMs) {
      _guidSeq = (_guidSeq + 1) & 4095;
      if (_guidSeq === 0) ts += 1;
    } else {
      _guidSeq = 0;
    }
    _guidLastMs = ts;
    return _b36pad(ts, 10) + _b36pad(_guidWorker, 3) + _b36pad(_guidSeq, 3) + _rand36(4);
  }

  function entryGuid(it) {
    const n = (it && it.note) || {};
    return String(n.guid || (it && it.entry_guid) || (it && it.guid) || "").trim().toLowerCase();
  }

  function noteFieldsFromForm() {
    return {
      date: fromDatetimeLocal((document.getElementById("noteOpTime") || {}).value || ""),
      project: formatFieldValues(formFields["项目"]),
      description: (document.getElementById("noteDesc") || {}).value || "",
      site_version: formatFieldValues(formFields["现场版本"]),
      tags: serializeTags(formTags),
      guid: "",
    };
  }

  function formFingerprint(fields) {
    return [
      String((fields && fields.date) || ""),
      String((fields && fields.project) || ""),
      String((fields && fields.description) || ""),
      String((fields && fields.site_version) || ""),
      JSON.stringify((fields && fields.tags) || {}),
    ].join("\n");
  }

  function writeBackOpTime(stamp) {
    const opEl = document.getElementById("noteOpTime");
    if (!opEl || opEl.value || !stamp) return;
    opEl.value = toDatetimeLocal(stamp);
  }

  function noteToFormFields(note) {
    const n = note || {};
    return {
      date: noteOpTime(n),
      project: formatFieldValues(n["项目"]),
      description: n["描述"] || "",
      site_version: formatFieldValues(n["现场版本"]),
      tags: serializeTags(n["标签"]),
      guid: String(n.guid || "").trim(),
    };
  }

  function noteBlob(it) {
    const n = (it && it.note) || {};
    return [
      it && it.filename,
      n["操作时间"],
      n["项目"],
      n["描述"],
      n["现场版本"],
      n["补充"],
      n.guid,
      tagBlob(n),
      it && it.note_text,
    ]
      .join(" ")
      .toLowerCase();
  }

  function iconDownload() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>';
  }
  function iconEdit() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4Z"/></svg>';
  }
  function iconReplace() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>';
  }
  function iconTrash() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/><path d="M10 11v6M14 11v6"/></svg>';
  }
  function iconInfo() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>';
  }

  function noteHasContent(it) {
    const n = (it && it.note) || {};
    if (Object.keys(normalizeTagMap(n["标签"])).length) return true;
    if (noteOpTime(n)) return true;
    return NOTE_KEYS.some(function (k) {
      return String(n[k] || "").trim();
    });
  }

  function noteTipHtml(it) {
    const n = (it && it.note) || {};
    const keys = NOTE_KEYS;
    const rows = keys
      .filter(function (k) {
        const val = k === "操作时间" ? noteOpTime(n) : n[k];
        return OPTION_KEYS.indexOf(k) >= 0
          ? formatFieldValues(val)
          : String(val || "").trim();
      })
      .map(function (k) {
        const raw = k === "操作时间" ? noteOpTime(n) : n[k];
        const val = OPTION_KEYS.indexOf(k) >= 0 ? formatFieldValues(raw) : raw;
        return (
          '<div class="row"><span class="k">' +
          escapeHtml(k) +
          "</span><span>" +
          escapeHtml(val).replace(/\n/g, "<br>") +
          "</span></div>"
        );
      });
    const tags = normalizeTagMap(n["标签"]);
    Object.keys(tags).forEach(function (kind) {
      rows.push(
        '<div class="row"><span class="k">' +
          escapeHtml(kind) +
          "</span><span>" +
          escapeHtml(tags[kind].join("、")) +
          "</span></div>"
      );
    });
    if (!rows.length) {
      return '<div class="empty">未填写说明，可点「修改说明」补上</div>';
    }
    return rows.join("");
  }

  async function api(url, opt) {
    const extra = Object.assign({}, opt || {});
    const timeoutMs = extra.timeoutMs || 25000;
    delete extra.timeoutMs;
    const ctrl = new AbortController();
    const timer = setTimeout(function () {
      ctrl.abort();
    }, timeoutMs);
    extra.signal = extra.signal || ctrl.signal;
    try {
      const resp = await fetch(url, Object.assign({ credentials: "same-origin" }, extra));
      const text = await resp.text();
      let data = {};
      try {
        data = text ? JSON.parse(text) : {};
      } catch (_) {
        data = { detail: text };
      }
      if (!resp.ok) {
        throw new Error(data.detail || resp.statusText);
      }
      return data;
    } catch (e) {
      if (e && e.name === "AbortError") {
        throw new Error("请求超时，请刷新重试");
      }
      throw e;
    } finally {
      clearTimeout(timer);
    }
  }

  async function loadStatus() {
    if (!hint) return;
    try {
      const st = await api("/api/status");
      const ftpOk = st.ftp && st.ftp.ok;
      const prefix = (st.onsite && st.onsite.images_ftp_prefix) || "onsite-images";
      if (ftpOk) {
        hint.textContent =
          "FTP 已配置 · " +
          (st.ftp.host || "") +
          " · 目录 " +
          prefix +
          " · 已有镜像可改说明或更换文件";
        hint.style.color = "var(--ok)";
      } else {
        hint.textContent = "FTP 未配置：请在 config.toml 开启 [ftp] enabled=true 并填写 host/user/base_path";
        hint.style.color = "var(--warn)";
      }
    } catch (e) {
      hint.textContent = "无法读取状态：" + e.message;
    }
  }

  function noteKey(it) {
    const n = (it && it.note) || {};
    const day = String(noteOpTime(n) || "").slice(0, 10);
    return (
      ["项目", "描述", "现场版本"]
        .map(function (k) {
          return String(n[k] || "").trim().toLowerCase();
        })
        .join("\n") +
      "\n" +
      day +
      "\n" +
      tagKey(n)
    );
  }

  function groupImages(images) {
    const map = {};
    const order = [];
    (images || []).forEach(function (it) {
      const guid = entryGuid(it);
      const listGroup = String((it && it.list_group) || "").trim();
      const key = listGroup
        ? "__lg__:" + listGroup
        : guid
        ? "__guid__:" + guid
        : noteHasContent(it)
        ? noteKey(it)
        : "__file__:" + String(it.filename || "").toLowerCase();
      if (!map[key]) {
        map[key] = { key: key, note: it.note || {}, items: [], guid: guid };
        order.push(map[key]);
      }
      map[key].items.push(it);
      if (guid) map[key].guid = guid;
    });
    return order;
  }

  function groupTitle(group) {
    const n = (group && group.note) || {};
    if (String(n["描述"] || "").trim()) return String(n["描述"]).trim();
    if (formatFieldValues(n["项目"])) return formatFieldValues(n["项目"]);
    return "未填写说明";
  }

  function selectedList() {
    return Object.keys(selectedNames).filter(function (k) {
      return selectedNames[k];
    });
  }

  function normPickName(name) {
    // author:AI_orion 勾选键去空白，避免全选接口与列表文件名对不上
    return String(name || "").trim();
  }

  function findPickedKey(name) {
    const key = normPickName(name);
    if (!key) return "";
    if (selectedNames[key]) return key;
    const low = key.toLowerCase();
    const keys = Object.keys(selectedNames);
    for (let i = 0; i < keys.length; i++) {
      if (selectedNames[keys[i]] && keys[i].toLowerCase() === low) return keys[i];
    }
    return "";
  }

  function isPicked(name) {
    return !!findPickedKey(name);
  }

  function setPicked(name, on) {
    const key = normPickName(name);
    if (!key) return false;
    const existing = findPickedKey(key);
    if (on) {
      if (!existing) selectedNames[key] = 1;
    } else if (existing) {
      delete selectedNames[existing];
    } else {
      delete selectedNames[key];
    }
    return true;
  }

  function pickNameFromBox(box) {
    const attr = (box && box.getAttribute("data-pick")) || "";
    try {
      return normPickName(decodeURIComponent(attr));
    } catch (_) {
      return normPickName(attr);
    }
  }

  function clearPicks(opts) {
    // author:AI_orion 换筛选或清空时丢掉上次全选，避免「已全选 N」还挂在新结果上
    pickReq += 1;
    selectedNames = {};
    setBatchMsg("");
    const pageBox = document.getElementById("imgSelectPage");
    if (pageBox) {
      pageBox.checked = false;
      pageBox.indeterminate = false;
    }
    if (opts && opts.reload) return;
    if (listEl) {
      listEl.querySelectorAll("input[data-pick],input[data-pick-group]").forEach(function (box) {
        box.checked = false;
        box.indeterminate = false;
      });
    }
    syncBatchBar();
  }

  function packPartCount(n) {
    const total = Math.max(0, Number(n) || 0);
    if (!total) return 0;
    return Math.ceil(total / BATCH_MAX);
  }

  function formatPackSize(n) {
    const bytes = Number(n) || 0;
    if (bytes <= 0) return "";
    if (bytes >= 1073741824) return (bytes / 1073741824).toFixed(2) + " GB";
    if (bytes >= 1048576) return (bytes / 1048576).toFixed(1) + " MB";
    return bytes + " B";
  }

  function formatPackDoneMsg(namesLen, parts, filename, sizeBytes) {
    // author:AI_orion 进度条只表示服务器打包；存盘进度在浏览器下载栏
    const name = String(filename || "").trim() || "onsite-images.zip";
    const count =
      parts > 1
        ? namesLen + " 个镜像，" + parts + " 个压缩包"
        : namesLen + " 个镜像";
    const size = formatPackSize(sizeBytes);
    return (
      "服务器打包完成，本页进度条到此结束。文件名：" +
      name +
      "（" +
      count +
      (size ? "，" + size : "") +
      "）。请到浏览器下载栏查看是否保存成功；未下完或失败可点「重新下载」。"
    );
  }

  function confirmPack(n, label, always) {
    const parts = packPartCount(n);
    const who = label || "镜像";
    if (parts <= 1 && !always) return true;
    if (parts <= 1) {
      return window.confirm("将打包 " + n + " 个" + who + "，是否继续？");
    }
    return window.confirm(
      "将打包 " +
        n +
        " 个" +
        who +
        "，按每包 " +
        BATCH_MAX +
        " 个拆成 " +
        parts +
        " 个压缩包后一次下载。是否继续？"
    );
  }

  function syncBatchBar() {
    const countEl = document.getElementById("imgBatchCount");
    const dlBtn = document.getElementById("imgBatchDl");
    const delBtn = document.getElementById("imgBatchDel");
    const clearBtn = document.getElementById("imgBatchClear");
    const pageBox = document.getElementById("imgSelectPage");
    const n = selectedList().length;
    const busy =
      (dlBtn && dlBtn.getAttribute("data-busy") === "1") ||
      (delBtn && delBtn.getAttribute("data-busy") === "1") ||
      (pageBox && pageBox.getAttribute("data-busy") === "1");
    if (countEl) countEl.textContent = "已选 " + n;
    if (dlBtn) dlBtn.disabled = n < 1 || busy;
    if (delBtn) delBtn.disabled = n < 1 || n > BATCH_MAX || busy;
    if (clearBtn) clearBtn.disabled = n < 1 || busy;
    if (pageBox) {
      pageBox.checked = imgTotalFiles > 0 && n >= imgTotalFiles;
      pageBox.indeterminate = n > 0 && n < imgTotalFiles;
    }
    if (!listEl) return;
    listEl.querySelectorAll(".gcard").forEach(function (card) {
      const groupBox = card.querySelector("input[data-pick-group]");
      const picks = card.querySelectorAll("input[data-pick]");
      if (!groupBox || !picks.length) return;
      let on = 0;
      picks.forEach(function (box) {
        if (box.checked) on += 1;
      });
      groupBox.checked = on === picks.length;
      groupBox.indeterminate = on > 0 && on < picks.length;
    });
  }

  function setBatchMsg(text, cls) {
    const el = document.getElementById("imgBatchMsg");
    if (!el) return;
    el.className = "msg " + (cls || "");
    el.textContent = text || "";
  }

  function filenameFromDisposition(header, fallback) {
    const text = String(header || "");
    const star = /filename\*=UTF-8''([^;]+)/i.exec(text);
    if (star) {
      try {
        return decodeURIComponent(star[1]);
      } catch (_) {}
    }
    const plain = /filename="?([^";]+)"?/i.exec(text);
    if (plain) return plain[1];
    return fallback;
  }

  function savePackJobState(jobId, namesLen, extra) {
    try {
      const prev = readPackJobState() || {};
      const data = Object.assign({}, prev, extra || {}, {
        job_id: jobId,
        names_len: namesLen || prev.names_len || 0,
        t: Date.now(),
      });
      if (!data.phase) data.phase = "packing";
      sessionStorage.setItem(PACK_JOB_KEY, JSON.stringify(data));
    } catch (_) {}
  }

  function readPackJobState() {
    try {
      const raw = sessionStorage.getItem(PACK_JOB_KEY);
      const data = raw ? JSON.parse(raw) : null;
      if (!data || !data.job_id) return null;
      return data;
    } catch (_) {
      return null;
    }
  }

  function clearPackJobState() {
    try {
      sessionStorage.removeItem(PACK_JOB_KEY);
    } catch (_) {}
  }

  function setPackRetryVisible(show, jobId, filename, fileId, guid) {
    document.querySelectorAll("[data-pack-retry]").forEach(function (btn) {
      btn.hidden = !show;
      if (show) {
        btn.setAttribute("data-job-id", jobId || "");
        btn.setAttribute("data-filename", filename || "onsite-images.zip");
        btn.setAttribute("data-file-id", fileId || "");
        btn.setAttribute("data-guid", guid || "");
      } else {
        btn.removeAttribute("data-job-id");
        btn.removeAttribute("data-filename");
        btn.removeAttribute("data-file-id");
        btn.removeAttribute("data-guid");
      }
    });
  }

  function packFileUrl(jobId, filename) {
    // author:AI_orion 地址以真实文件名结尾，下载栏才会按这个名字保存
    const name = filename || "onsite-images.zip";
    return "/api/onsite/images/pack-jobs/" + encodeURIComponent(jobId) + "/" + encodeURIComponent(name);
  }

  function startNativePackDownload(jobId, filename) {
    // author:AI_orion 由当前页面带 download 发起，下载栏才能定位到本机文件
    const name = filename || "onsite-images.zip";
    const a = document.createElement("a");
    a.href = packFileUrl(jobId, name);
    a.setAttribute("download", name);
    document.body.appendChild(a);
    a.click();
    setTimeout(function () {
      a.remove();
    }, 60000);
  }

  function setPackToastMsg(text) {
    const el = document.querySelector("#imgPackToast [data-pack-toast-msg]");
    if (el) el.textContent = text || "";
  }

  function setPackToastTitle(text) {
    const el = document.querySelector("#imgPackToast [data-pack-toast-title]");
    if (el) el.textContent = text || "正在打包";
  }

  function setPackToastVisible(on) {
    const toast = document.getElementById("imgPackToast");
    if (toast) toast.classList.toggle("on", !!on);
  }

  function dismissPackToast() {
    // author:AI_orion 用户关过就记住，刷新不再把上次完成提示弹回来
    setPackToastVisible(false);
    const saved = readPackJobState();
    if (saved && saved.job_id) {
      savePackJobState(saved.job_id, saved.names_len, { toast_dismissed: true });
    }
  }

  function setPackProgress(pct, show, root) {
    // author:AI_orion 批量栏、悬浮条、对话卡片上的打包进度；不代表浏览器已存盘
    const n = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
    const seen = [];
    function apply(scope) {
      if (!scope || !scope.querySelectorAll) return;
      scope.querySelectorAll("[data-pack-progress]").forEach(function (wrap) {
        if (seen.indexOf(wrap) >= 0) return;
        seen.push(wrap);
        wrap.classList.toggle("on", !!show);
        const fill = wrap.querySelector("[data-pack-fill]");
        const label = wrap.querySelector("[data-pack-pct]");
        if (fill) fill.style.width = n + "%";
        if (label) label.textContent = show ? "打包 " + n + "%" : "";
      });
    }
    if (root && root !== document) apply(root);
    apply(document);
  }

  function sleepMs(ms, signal) {
    return new Promise(function (resolve, reject) {
      const timer = setTimeout(resolve, ms);
      if (!signal) return;
      const onAbort = function () {
        clearTimeout(timer);
        reject(new DOMException("Aborted", "AbortError"));
      };
      if (signal.aborted) {
        onAbort();
        return;
      }
      signal.addEventListener("abort", onAbort, { once: true });
    });
  }

  async function readFetchError(resp, fallback) {
    let detail = fallback || resp.statusText || "请求失败";
    try {
      const data = JSON.parse(await resp.text());
      detail = data.detail || data.error || data.message || detail;
      if (detail && typeof detail === "object") {
        detail = (detail.error && detail.error.message) || detail.message || fallback;
      }
    } catch (_) {}
    return typeof detail === "string" ? detail : fallback;
  }

  async function followPackJob(jobId, signal, onProgress) {
    // author:AI_orion 这里只跟打包进度；浏览器下载在创建任务时已经挂上
    let lastInfo = null;
    while (true) {
      const st = await fetch("/api/onsite/images/pack-jobs/" + encodeURIComponent(jobId), {
        credentials: "same-origin",
        signal: signal || undefined,
      });
      if (!st.ok) throw new Error(await readFetchError(st, "无法读取打包进度"));
      const info = await st.json();
      lastInfo = info;
      if (onProgress) onProgress(info);
      if (info.status === "error") throw new Error(info.error || info.message || "打包失败");
      if (info.status === "done") break;
      await sleepMs(400, signal);
    }
    const filename = (lastInfo && lastInfo.filename) || "onsite-images.zip";
    const sizeBytes = lastInfo && lastInfo.size_bytes;
    const fileId = (lastInfo && lastInfo.file_id) || "";
    const fileGuid = (lastInfo && lastInfo.guid) || "";
    if (!fileId) throw new Error("打包结果没有生成");
    savePackJobState(jobId, (lastInfo && lastInfo.total) || 0, {
      phase: "ready",
      filename: filename,
      size_bytes: sizeBytes || 0,
      file_id: fileId,
      guid: fileGuid,
      toast_dismissed: false,
    });
    setPackRetryVisible(true, jobId, filename, fileId, fileGuid);
    return { filename: filename, size_bytes: sizeBytes || 0 };
  }

  async function packJobDownload(names, signal, onProgress) {
    // author:AI_orion 任务一创建就发起浏览器下载，避免打包结束后再点链接被丢掉
    const start = await fetch("/api/onsite/images/pack-jobs", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ names: names, guid: frsNewGuid() }),
      signal: signal || undefined,
    });
    if (!start.ok) throw new Error(await readFetchError(start, "无法开始打包"));
    const launched = await start.json();
    const jobId = launched.job_id;
    if (!jobId) throw new Error("打包任务创建失败");
    startNativePackDownload(jobId, launched.filename || "onsite-images.zip");
    savePackJobState(jobId, Array.isArray(names) ? names.length : 0, {
      phase: "packing",
      toast_dismissed: false,
    });
    if (onProgress) onProgress(launched);
    try {
      return await followPackJob(jobId, signal, onProgress);
    } catch (e) {
      if (!(e && e.name === "AbortError")) clearPackJobState();
      throw e;
    }
  }

  let jobTitleTimer = null;
  let jobTitleOrig = "";
  let pendingJobAlert = "";

  function stopJobTitleFlash() {
    if (jobTitleTimer) {
      clearInterval(jobTitleTimer);
      jobTitleTimer = null;
    }
    if (jobTitleOrig) {
      document.title = jobTitleOrig;
      jobTitleOrig = "";
    }
  }

  function pageIsAway() {
    return (
      document.visibilityState !== "visible" ||
      (typeof document.hasFocus === "function" && !document.hasFocus())
    );
  }

  function requestJobNotify() {
    try {
      if ("Notification" in window && Notification.permission === "default") {
        Notification.requestPermission();
      }
    } catch (_) {}
  }

  function notifyJobDone(title, body, ok) {
    // author:AI_orion 切走窗口时用系统通知+标题闪烁，回来后再弹一次，避免打包完成没人看见
    const text = String(body || title || "");
    const head = String(title || (ok ? "打包完成" : "打包失败"));
    try {
      if (pageIsAway() && "Notification" in window && Notification.permission === "granted") {
        const note = new Notification(head, { body: text, tag: "aibot-onsite-pack" });
        setTimeout(function () {
          try {
            note.close();
          } catch (_) {}
        }, 15000);
      }
    } catch (_) {}
    if (!pageIsAway()) return;
    stopJobTitleFlash();
    jobTitleOrig = document.title;
    let n = 0;
    const prefix = ok ? "【打包完成】" : "【打包失败】";
    jobTitleTimer = setInterval(function () {
      document.title = n % 2 ? jobTitleOrig : prefix + jobTitleOrig;
      n += 1;
    }, 900);
    pendingJobAlert = head + (text ? "\n" + text : "");
    function fire() {
      if (document.visibilityState !== "visible") return;
      const msg = pendingJobAlert;
      pendingJobAlert = "";
      stopJobTitleFlash();
      document.removeEventListener("visibilitychange", fire);
      window.removeEventListener("focus", fire);
      if (msg) window.alert(msg);
    }
    document.addEventListener("visibilitychange", fire);
    window.addEventListener("focus", fire);
  }

  function saveBlobFile(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "download";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 4000);
  }

  async function exportFilteredExcel() {
    // author:AI_orion 按当前筛选条件导出全部命中，不跟当前页走
    if (!exportBtn || exportBtn.getAttribute("data-busy") === "1") return;
    exportBtn.setAttribute("data-busy", "1");
    exportBtn.disabled = true;
    exportBtn.textContent = "导出中…";
    setMsg("正在按当前筛选导出 Excel…", "run");
    const ctrl = new AbortController();
    const timer = setTimeout(function () {
      ctrl.abort();
    }, 120000);
    try {
      const params = currentFilterParams();
      const fileGuid = frsNewGuid();
      const resp = await fetch("/api/onsite/images/export-tickets?" + params.toString(), {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ guid: fileGuid }),
        signal: ctrl.signal,
      });
      if (!resp.ok) throw new Error(await readFetchError(resp, "导出失败"));
      const data = await resp.json();
      await frsDownload(data.file_id, data.guid || fileGuid, data.filename || "镜像检索.xlsx");
      setMsg("已导出 Excel", "ok");
    } catch (e) {
      setMsg(e && e.name === "AbortError" ? "导出超时" : e.message || "导出失败", "err");
    } finally {
      clearTimeout(timer);
      exportBtn.removeAttribute("data-busy");
      exportBtn.disabled = false;
      exportBtn.textContent = "导出 Excel";
    }
  }

  async function postPackDownload(url, body, namesLen, setBusyBtn, idleLabel, resumeJobId) {
    if (packSessionLive) return;
    const dlBtn = document.getElementById("imgBatchDl");
    const delBtn = document.getElementById("imgBatchDel");
    packSessionLive = true;
    setPackRetryVisible(false);
    if (setBusyBtn) {
      setBusyBtn.setAttribute("data-busy", "1");
      setBusyBtn.disabled = true;
      setBusyBtn.textContent = "打包中…";
    }
    if (dlBtn && dlBtn !== setBusyBtn) dlBtn.disabled = true;
    if (delBtn) delBtn.disabled = true;
    requestJobNotify();
    const parts = packPartCount(namesLen);
    setPackToastTitle("正在打包");
    setPackToastVisible(true);
    setPackProgress(0, true);
    const startMsg = resumeJobId
      ? "正在恢复上次打包进度…"
      : parts > 1
        ? "正在拉取并打包 " + namesLen + " 个镜像（约 " + parts + " 包）…"
        : "正在拉取并打包 " + namesLen + " 个镜像…";
    setBatchMsg(startMsg, "run");
    setPackToastMsg(startMsg);
    const ctrl = new AbortController();
    let timedOut = false;
    const timer = setTimeout(function () {
      timedOut = true;
      ctrl.abort();
    }, PACK_WAIT_MS);
    let keepToast = false;
    try {
      const onProgress = function (info) {
        const pct = Number((info && info.pct) || 0);
        setPackProgress(pct, true);
        if (setBusyBtn) setBusyBtn.textContent = "打包中 " + Math.round(pct) + "%";
        if (info && info.message) {
          setBatchMsg(info.message, "run");
          setPackToastMsg(info.message);
        }
      };
      const result = resumeJobId
        ? await followPackJob(resumeJobId, ctrl.signal, onProgress)
        : await packJobDownload(body.names, ctrl.signal, onProgress);
      const savedName = result && result.filename ? result.filename : result;
      const sizeBytes = result && result.size_bytes;
      const done = formatPackDoneMsg(namesLen, parts, savedName, sizeBytes);
      setPackProgress(0, false);
      setPackToastTitle("打包完成");
      setPackToastVisible(true);
      setBatchMsg(done, "ok");
      setPackToastMsg(done);
      keepToast = true;
      notifyJobDone("压缩包已打好", done, true);
    } catch (e) {
      if (e && e.name === "AbortError" && !timedOut) {
        setPackToastTitle("打包未完成");
        setPackToastVisible(true);
        setBatchMsg("打包仍在后台进行。回到本页会自动继续，完成后可点「重新下载」。", "run");
        setPackToastMsg("打包仍在后台进行");
        keepToast = true;
      } else {
        const fail = timedOut
          ? "打包等待超时。任务可能仍在服务器，可刷新后点「重新下载」或减少勾选后重试。"
          : (e && e.message) || "打包失败";
        if (!(e && e.name === "AbortError")) clearPackJobState();
        setPackProgress(0, false);
        setPackToastTitle("打包失败");
        setPackToastVisible(true);
        setBatchMsg(fail, "err");
        setPackToastMsg(fail);
        notifyJobDone("镜像打包失败", fail, false);
      }
    } finally {
      clearTimeout(timer);
      packSessionLive = false;
      if (!keepToast) {
        setPackProgress(0, false);
        setPackToastVisible(false);
      }
      if (setBusyBtn) {
        setBusyBtn.removeAttribute("data-busy");
        setBusyBtn.textContent = idleLabel || "打包下载";
      }
      syncBatchBar();
    }
  }

  async function resumePackJobIfAny() {
    const saved = readPackJobState();
    if (!saved || packSessionLive) return;
    if (saved.phase === "ready") {
      // author:AI_orion 已完成的任务只保留「重新下载」，不再弹出上次完成提示
      setPackRetryVisible(true, saved.job_id, saved.filename || "onsite-images.zip", saved.file_id, saved.guid);
      setPackProgress(0, false);
      setPackToastVisible(false);
      return;
    }
    await postPackDownload(
      "",
      { names: [] },
      saved.names_len || 0,
      document.getElementById("imgBatchDl"),
      "打包下载",
      saved.job_id
    );
  }

  async function downloadPicked() {
    const names = selectedList();
    if (!names.length) return;
    if (packSessionLive) return;
    if (!confirmPack(names.length, "已选镜像")) return;
    await postPackDownload(
      "/api/onsite/images/download-batch",
      { names: names },
      names.length,
      document.getElementById("imgBatchDl"),
      "打包下载"
    );
  }

  async function selectAllFiltered(want) {
    const pageBox = document.getElementById("imgSelectPage");
    if (!want) {
      clearPicks();
      return;
    }
    const req = ++pickReq;
    if (pageBox) {
      pageBox.setAttribute("data-busy", "1");
      pageBox.disabled = true;
    }
    setBatchMsg("正在勾选当前筛选的全部镜像…", "run");
    try {
      const data = await api("/api/onsite/images/filenames?" + currentFilterParams().toString(), {
        timeoutMs: 120000,
      });
      if (req !== pickReq) return;
      selectedNames = {};
      (data.names || []).forEach(function (name) {
        setPicked(name, true);
      });
      (allImages || []).forEach(function (it) {
        const name = normPickName(it && it.filename);
        if (name && !isPicked(name)) setPicked(name, true);
      });
      imgTotalFiles = Number(data.total_files || selectedList().length || imgTotalFiles || 0);
      renderImages();
      setBatchMsg("已全选 " + selectedList().length + " 个镜像", "ok");
    } catch (e) {
      if (req !== pickReq) return;
      if (pageBox) pageBox.checked = false;
      setBatchMsg((e && e.message) || "全选失败", "err");
    } finally {
      if (req !== pickReq) return;
      if (pageBox) {
        pageBox.removeAttribute("data-busy");
        pageBox.disabled = false;
      }
      syncBatchBar();
    }
  }

  async function deletePicked() {
    const names = selectedList();
    if (!names.length) return;
    if (names.length > BATCH_MAX) {
      window.alert("删除一次最多 " + BATCH_MAX + " 个镜像，请缩小勾选或分批删除");
      return;
    }
    if (
      !confirm(
        "确定从 FTP 删除已选的 " +
          names.length +
          " 个镜像？同组未勾选的文件不受影响。此操作不可恢复。"
      )
    ) {
      return;
    }
    const dlBtn = document.getElementById("imgBatchDl");
    const delBtn = document.getElementById("imgBatchDel");
    if (delBtn) {
      delBtn.setAttribute("data-busy", "1");
      delBtn.disabled = true;
      delBtn.textContent = "删除中…";
    }
    if (dlBtn) dlBtn.disabled = true;
    setBatchMsg("正在删除 " + names.length + " 个镜像…", "run");
    try {
      const data = await api("/api/onsite/images/delete-batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ names: names }),
        timeoutMs: 180000,
      });
      const deleted = (data && data.deleted) || [];
      const missing = (data && data.missing) || [];
      names.forEach(function (name) {
        delete selectedNames[name];
      });
      deleted.forEach(function (name) {
        delete selectedNames[name];
      });
      missing.forEach(function (name) {
        delete selectedNames[name];
      });
      let msg = "已删除 " + (data.count || deleted.length) + " 个镜像";
      if (missing.length) msg += "，未找到 " + missing.length + " 个";
      setBatchMsg(msg, missing.length ? "err" : "ok");
      setMsg(msg, missing.length ? "err" : "ok");
      await loadImages();
    } catch (e) {
      setBatchMsg((e && e.message) || "批量删除失败", "err");
    } finally {
      if (delBtn) {
        delBtn.removeAttribute("data-busy");
        delBtn.textContent = "批量删除";
      }
      syncBatchBar();
    }
  }

  function renderImages() {
    if (!listEl) return;
    const q = ((filter && filter.value) || "").trim();
    if (!allImages.length) {
      listEl.innerHTML = q
        ? '<div style="color:var(--muted);font-size:13px">没有匹配「' +
          escapeHtml(q) +
          "」的说明或镜像</div>"
        : '<div style="color:var(--muted);font-size:13px">还没有镜像，请先上传</div>';
      syncBatchBar();
      return;
    }
    const groups = groupImages(allImages);
    if (!groups.length) {
      listEl.innerHTML =
        '<div style="color:var(--muted);font-size:13px">没有匹配「' +
        escapeHtml(q) +
        "」的说明或镜像</div>";
      syncBatchBar();
      return;
    }
    listEl.innerHTML = groups
      .map(function (g) {
        const n = g.note || {};
        const title = escapeHtml(groupTitle(g));
        const empty = !noteHasContent({ note: n });
        const chips =
          CHIP_KEYS
            .filter(function (k) {
              const raw = k === "操作时间" ? noteOpTime(n) : n[k];
              return OPTION_KEYS.indexOf(k) >= 0
                ? formatFieldValues(raw)
                : String(raw || "").trim();
            })
            .map(function (k) {
              const raw = k === "操作时间" ? noteOpTime(n) : n[k];
              const val = OPTION_KEYS.indexOf(k) >= 0 ? formatFieldValues(raw) : raw;
              return (
                "<span>" +
                escapeHtml(k) +
                " <b>" +
                escapeHtml(val) +
                "</b></span>"
              );
            })
            .join("") + tagChipHtml(n);
        const first = encodeURIComponent(g.items[0].filename || "");
        const groupOn =
          g.items.length &&
          g.items.every(function (it) {
            return isPicked(it.filename);
          })
            ? " checked"
            : "";
        const files = g.items
          .map(function (it) {
            const raw = String(it.filename || "");
            const encoded = encodeURIComponent(raw);
            const on = isPicked(raw) ? " checked" : "";
            return (
              '<div class="grow"><label class="pick"><input type="checkbox" data-pick="' +
              encoded +
              '"' +
              on +
              ' /></label><span class="name">' +
              escapeHtml(raw) +
              '</span><span class="ops">' +
              '<button class="btn icon" type="button" data-frs-name="' +
              encoded +
              '" title="下载" aria-label="下载">' +
              iconDownload() +
              "</button>" +
              '<button class="btn icon" type="button" title="更换文件" aria-label="更换文件" data-replace="' +
              encoded +
              '">' +
              iconReplace() +
              "</button>" +
              '<button class="btn icon danger" type="button" title="删除" aria-label="删除" data-del="' +
              encoded +
              '">' +
              iconTrash() +
              "</button></span></div>"
            );
          })
          .join("");
        return (
          '<div class="gcard"><div class="ghead"><label class="pick" title="勾选本组"><input type="checkbox" data-pick-group' +
          groupOn +
          ' /></label><div class="gtxt"><div class="gdesc' +
          (empty ? " empty" : "") +
          '">' +
          title +
          "</div>" +
          (chips ? '<div class="gmeta">' + chips + "</div>" : "") +
          (entryGuid(g) || entryGuid({ note: n })
            ? '<div class="gguid">GUID <code>' +
              escapeHtml(entryGuid(g) || entryGuid({ note: n })) +
              "</code></div>"
            : "") +
          '</div><div class="gcount">' +
          g.items.length +
          ' 个镜像</div><button class="btn icon" type="button" title="修改说明" aria-label="修改说明" data-edit="' +
          first +
          '">' +
          iconEdit() +
          '</button></div><div class="gfiles">' +
          files +
          "</div></div>"
        );
      })
      .join("");
    listEl.querySelectorAll("[data-del]").forEach(function (btn) {
      btn.onclick = function () {
        const name = decodeURIComponent(btn.getAttribute("data-del") || "");
        if (!name || !confirm("从 FTP 删除 " + name + " ？同组其它镜像不受影响。")) return;
        api("/api/onsite/images?name=" + encodeURIComponent(name), { method: "DELETE" })
          .then(function () {
            delete selectedNames[name];
            setMsg("已删除 " + name, "ok");
            return loadImages();
          })
          .catch(function (e) {
            setMsg(e.message, "err");
          });
      };
    });
    listEl.querySelectorAll("[data-edit]").forEach(function (btn) {
      btn.onclick = function () {
        openNoteModal(decodeURIComponent(btn.getAttribute("data-edit") || ""));
      };
    });
    listEl.querySelectorAll("[data-replace]").forEach(function (btn) {
      btn.onclick = function () {
        startReplace(decodeURIComponent(btn.getAttribute("data-replace") || ""));
      };
    });
    syncBatchBar();
  }

  function findImage(name) {
    const key = String(name || "").toLowerCase();
    return allImages.find(function (it) {
      return String(it.filename || "").toLowerCase() === key;
    });
  }

  function openNoteModal(name) {
    const it = findImage(name);
    if (!it || !modal) return;
    const group = groupImages(allImages).find(function (g) {
      return (g.items || []).some(function (row) {
        return String(row.filename || "").toLowerCase() === String(name || "").toLowerCase();
      });
    });
    const items = (group && group.items) || [it];
    editingNames = items.map(function (row) {
      return row.filename;
    });
    editingGuid = (group && group.guid) || entryGuid({ note: (group && group.note) || it.note || {} }) || newEntryGuid();
    const n = (group && group.note) || it.note || {};
    const title = document.getElementById("noteModalName");
    if (title) {
      title.textContent =
        "本组共 " +
        editingNames.length +
        " 个镜像，保存后一起更新。";
    }
    const opEl = document.getElementById("editOpTime");
    if (opEl) opEl.value = toDatetimeLocal(noteOpTime(n));
    document.getElementById("editDesc").value = n["描述"] || "";
    editFields = {
      项目: parseFieldValues(n["项目"]),
      现场版本: parseFieldValues(n["现场版本"]),
    };
    editTags = cloneTags(n["标签"]);
    renderTagPicker(document.getElementById("editTagPicker"));
    setModalMsg("", "");
    modal.classList.add("on");
  }

  function closeNoteModal() {
    editingNames = [];
    editingGuid = "";
    editTags = {};
    editFields = emptyFields();
    if (modal) modal.classList.remove("on");
    setModalMsg("", "");
  }

  async function saveNoteModal() {
    if (!editingNames.length) return;
    const miss = missingRequired(editFields, editTags);
    if (miss.length) {
      setModalMsg("请选择必填项：" + miss.join("、"), "err");
      return;
    }
    const payload = {
      操作时间: fromDatetimeLocal((document.getElementById("editOpTime") || {}).value || ""),
      项目: formatFieldValues(editFields["项目"]),
      现场版本: formatFieldValues(editFields["现场版本"]),
      描述: document.getElementById("editDesc").value || "",
      标签: serializeTags(editTags),
      guid: editingGuid || newEntryGuid(),
    };
    const names = editingNames.slice();
    setModalMsg("正在保存 " + names.length + " 个镜像说明…", "run");
    try {
      for (let i = 0; i < names.length; i++) {
        await api("/api/onsite/images?name=" + encodeURIComponent(names[i]), {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      }
      setMsg("已更新本组 " + names.length + " 个镜像说明", "ok");
      closeNoteModal();
      await loadImages();
    } catch (e) {
      setModalMsg(e.message || "保存失败", "err");
      setMsg(e.message, "err");
    }
  }

  function startReplace(name) {
    if (!name || uploading || !replaceInput) return;
    replacingName = name;
    replaceInput.value = "";
    replaceInput.click();
  }

  function currentFilterParams() {
    const params = new URLSearchParams();
    const q = ((filter && filter.value) || "").trim();
    const tags = serializeTags(collectFilterTags());
    const fields = collectFieldFilters();
    const dates = collectDateRange();
    if (q) params.set("q", q);
    if (tags && Object.keys(tags).length) params.set("tags", JSON.stringify(tags));
    Object.keys(FIELD_QUERY).forEach(function (kind) {
      const val = fields[kind];
      if (val && val.length) params.set(FIELD_QUERY[kind], JSON.stringify(val));
    });
    if (dates.from) params.set("date_from", dates.from);
    if (dates.to) params.set("date_to", dates.to);
    const sorts = collectSortKeys();
    if (sorts.length) params.set("sort", sorts.join(","));
    params.set("include_tags", "1");
    params.set("_", String(Date.now()));
    return params;
  }

  function renderListMeta(busyText) {
    // author:AI_orion 展示当前筛选命中的条目/文件总数，不跟当前页走
    const meta = document.getElementById("imgMeta");
    if (!meta) return;
    if (busyText) {
      meta.textContent = busyText;
      return;
    }
    const params = currentFilterParams();
    const filtered = !!(
      params.get("q") ||
      params.get("tags") ||
      params.get("project") ||
      params.get("site_version") ||
      params.get("operator") ||
      params.get("date_from") ||
      params.get("date_to")
    );
    const extra = !!(
      params.get("tags") ||
      params.get("project") ||
      params.get("site_version") ||
      params.get("operator") ||
      params.get("date_from") ||
      params.get("date_to")
    );
    const how = imgBackend === "qdrant" ? "混合检索" : "服务端检索";
    const counts = imgTotal + " 条 · " + imgTotalFiles + " 个镜像";
    meta.textContent = filtered
      ? how + (extra ? "（含筛选）" : "") + " · " + counts
      : "共 " + counts;
  }

  function refreshPagePicks() {
    if (!listEl) return;
    listEl.querySelectorAll("input[data-pick]").forEach(function (box) {
      box.checked = isPicked(pickNameFromBox(box));
    });
  }

  async function loadImages() {
    if (!listEl) return;
    const req = ++listReq;
    const params = currentFilterParams();
    const q = params.get("q") || "";
    const busyText =
      q ||
      params.get("tags") ||
      params.get("project") ||
      params.get("site_version") ||
      params.get("operator") ||
      params.get("date_from") ||
      params.get("date_to")
        ? "正在检索…"
        : "正在加载列表…";
    renderListMeta(busyText);
    setListBusy(true, busyText);
    try {
      if (listPager) {
        listPager.applyQuery(params);
      } else {
        params.set("page", "1");
        params.set("page_size", "10");
      }
      const data = await api("/api/onsite/images?" + params.toString());
      if (req !== listReq) return;
      allImages = data.images || [];
      imgTotal = Number(data.total || 0);
      imgTotalFiles = Number(data.total_files || 0);
      imgBackend = data.backend || "";
      applyCatalog(data.options || {});
      if (listPager) {
        listPager.syncFromResponse(data);
        listPager.setHint(
          "共 " + imgTotal + " 条" + (imgTotalFiles ? " · " + imgTotalFiles + " 个镜像" : "")
        );
      }
      renderListMeta();
      renderImages();
      if (pendingFiles.length) renderPending();
    } catch (e) {
      if (req !== listReq) return;
      allImages = [];
      imgTotal = 0;
      imgTotalFiles = 0;
      imgBackend = "";
      const meta = document.getElementById("imgMeta");
      if (meta) meta.textContent = "";
      listEl.innerHTML =
        '<div class="msg err">' + escapeHtml(e.message) + "</div>";
      syncBatchBar();
    } finally {
      if (req === listReq) setListBusy(false);
    }
  }

  function setListBusy(on, text) {
    if (searchBusy) searchBusy.hidden = !on;
    if (searchBusyText && on) searchBusyText.textContent = text || "正在检索…";
    if (searchBtn) {
      searchBtn.disabled = !!on;
      searchBtn.textContent = on ? "检索中…" : "检索";
    }
    if (exportBtn && exportBtn.getAttribute("data-busy") !== "1") {
      exportBtn.disabled = !!on;
    }
    if (listEl) listEl.style.opacity = on ? "0.55" : "";
  }

  function uploadOne(file, fields, storedName, replace, report, replaceName) {
    // author:AI_orion 先申请，再把文件直接交给 frs，入库完成的 websocket 到达后才算成功
    const name = storedName || file.name;
    const fileGuid = frsNewGuid();
    function say(text) {
      if (report) report(text);
    }
    say("正在申请上传");
    const ticket = {
      guid: fileGuid,
      entry_guid: fields.guid || "",
      filename: name,
      project: fields.project || "",
      site_version: fields.site_version || "",
      description: fields.description || "",
      date: fields.date || "",
      tags: fields.tags || {},
      replace: !!replace,
    };
    if (replaceName) ticket.replace_name = replaceName;
    return api("/api/onsite/images/upload-tickets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(ticket),
      timeoutMs: 60000,
    })
      .then(function () {
        say("正在上传");
        return frsPutFile(fileGuid, file, function (pct) {
          if (fill) fill.style.width = pct + "%";
          if (replace && replaceFill) replaceFill.style.width = pct + "%";
          if (pct >= 100) say("文件已传完，正在写入镜像库");
        });
      })
      .then(function () {
        say("正在确认已写入检索库");
        return frsWaitUpload(fileGuid);
      })
      .then(function () {
        return { ok: true, name: name };
      })
      .catch(function (err) {
        return { ok: false, name: name, error: (err && err.message) || "上传失败" };
      });
  }

  function formatSize(n) {
    const x = Number(n) || 0;
    if (x < 1024) return x + " B";
    if (x < 1024 * 1024) return (x / 1024).toFixed(1) + " KB";
    if (x < 1024 * 1024 * 1024) return (x / 1024 / 1024).toFixed(1) + " MB";
    return (x / 1024 / 1024 / 1024).toFixed(2) + " GB";
  }

  // author:AI_orion 拖入/点选只进待传列表，确认上传后才发 FTP；同名不覆盖，改名保持后缀
  function pendingClashHint(idx) {
    const item = pendingFiles[idx];
    if (!item) return "";
    const key = String(item.name || "").toLowerCase();
    let dup = 0;
    pendingFiles.forEach(function (it) {
      if (String(it.name || "").toLowerCase() === key) dup += 1;
    });
    if (dup > 1) return "与待传列表中其他文件同名";
    const stored = allImages.find(function (it) {
      return String(it.filename || "").toLowerCase() === key;
    });
    if (stored) return "与已入库文件同名";
    return "";
  }

  function applyPendingName(idx, raw) {
    const item = pendingFiles[idx];
    if (!item) return;
    try {
      const next = sanitizeUploadName(raw);
      if (next === item.name) return;
      item.name = next;
    } catch (e) {
      setMsg("文件名无效：" + (e && e.message ? e.message : e), "err");
      renderPending();
      return;
    }
    renderPending();
  }

  function renderPending() {
    const box = document.getElementById("pendingBox");
    const list = document.getElementById("pendingList");
    const label = document.getElementById("dropLabel");
    const confirmBtn = document.getElementById("uploadBtn");
    const clearBtn = document.getElementById("clearPending");
    if (label) {
      label.textContent = pendingFiles.length
        ? "已选 " + pendingFiles.length + " 个包，可继续拖入追加"
        : "拖拽或点击选择镜像包";
    }
    if (box) box.hidden = !pendingFiles.length;
    if (confirmBtn) confirmBtn.disabled = !pendingFiles.length || uploading;
    if (clearBtn) clearBtn.disabled = !pendingFiles.length || uploading;
    if (!list) return;
    list.innerHTML = pendingFiles
      .map(function (item, i) {
        const hint = pendingClashHint(i);
        const orig = item.file && item.file.name;
        const origHint =
          orig && orig !== item.name
            ? '<p class="orig-hint">原文件：' + escapeHtml(orig) + "</p>"
            : "";
        return (
          '<div class="' +
          (hint ? "pend clash" : "pend") +
          '"><input class="name-edit" type="text" data-name-idx="' +
          i +
          '" value="' +
          escapeHtml(item.name) +
          '"' +
          (uploading ? " disabled" : "") +
          ' /><span class="sz">' +
          formatSize(item.file && item.file.size) +
          '</span><button class="btn" type="button" data-unpick="' +
          i +
          '">移除</button>' +
          (hint ? '<p class="clash-hint">' + escapeHtml(hint) + "</p>" : "") +
          origHint +
          "</div>"
        );
      })
      .join("");
    list.querySelectorAll("[data-unpick]").forEach(function (btn) {
      btn.onclick = function () {
        if (uploading) return;
        const idx = Number(btn.getAttribute("data-unpick") || -1);
        if (idx < 0) return;
        pendingFiles.splice(idx, 1);
        renderPending();
      };
    });
    list.querySelectorAll("[data-name-idx]").forEach(function (inp) {
      inp.addEventListener("click", function (ev) {
        ev.stopPropagation();
      });
      inp.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter") {
          ev.preventDefault();
          inp.blur();
        }
      });
      inp.addEventListener("blur", function () {
        if (uploading) return;
        const idx = Number(inp.getAttribute("data-name-idx") || -1);
        applyPendingName(idx, inp.value);
      });
    });
  }

  async function uploadFiles(files) {
    if (uploading || !files.length) return;
    uploading = true;
    renderPending();
    if (bar) bar.classList.add("on");
    const fields = noteFieldsFromForm();
    if (!fields.date) fields.date = nowOpTimeStamp();
    writeBackOpTime(fields.date);
    const fingerprint = formFingerprint(fields);
    if (lastUploadGuid && lastUploadFingerprint === fingerprint) {
      fields.guid = lastUploadGuid;
    } else {
      fields.guid = newEntryGuid();
    }
    let okCount = 0;
    const fails = [];
    const leftover = [];
    for (let i = 0; i < files.length; i++) {
      const item = files[i];
      const name = item.name;
      const prefix = i + 1 + "/" + files.length + "  " + name + "：";
      setMsg(prefix + "正在上传", "run");
      if (fill) fill.style.width = "0%";
      const result = await uploadOne(item.file, fields, name, false, function (stage) {
        setMsg(prefix + stage, "run");
      });
      if (result.ok) okCount += 1;
      else {
        leftover.push(item);
        fails.push(result.name + "（" + result.error + "）");
      }
    }
    pendingFiles = leftover;
    uploading = false;
    if (bar) bar.classList.remove("on");
    renderPending();
    let text = "完成：成功 " + okCount + " / 共 " + files.length;
    if (fails.length) text += "；失败 " + fails.slice(0, 3).join("、") + (fails.length > 3 ? "…" : "");
    if (okCount) {
      lastUploadGuid = fields.guid;
      lastUploadFingerprint = fingerprint;
      text += "。时间、描述、标签已保留，可继续选文件上传";
      if (!fails.length) text += "（相同说明会追加到同一条）";
    }
    setMsg(text, fails.length ? "err" : "ok");
    showUploadToast(okCount, files.length, fails.length > 0);
    await loadImages();
  }

  async function loadStoredNames() {
    // author:AI_orion 确认上传前一次取回全部文件名，不再按每个文件扫整库
    const data = await api("/api/onsite/images/filenames");
    const out = {};
    (data.names || []).forEach(function (name) {
      const text = String(name || "").trim();
      if (text) out[text.toLowerCase()] = true;
    });
    return out;
  }

  function nextFreeUploadName(name, taken) {
    const raw = basenameOf(name) || "file.bin";
    const parts = splitUploadNameExt(raw);
    let candidate = raw;
    let n = 2;
    while (n < 1000) {
      const key = candidate.toLowerCase();
      if (!taken[key]) {
        taken[key] = true;
        return candidate;
      }
      candidate = parts.stem + "_" + n + parts.ext;
      n += 1;
    }
    throw new Error("无法生成不重复文件名");
  }

  function confirmSuggestedNames(rows) {
    const list = rows
      .slice(0, 12)
      .map(function (r) {
        return r.from + "  →  " + r.to;
      })
      .join("\n");
    const extra = rows.length > 12 ? "\n…共 " + rows.length + " 个" : "";
    return window.confirm(
      "以下文件名已存在（已入库或待传列表重复）。建议改名，后缀保持不变：\n\n" +
        list +
        extra +
        "\n\n使用建议文件名继续上传？点「取消」可回到列表自行修改文件名。"
    );
  }

  async function pickFiles(fileList) {
    if (uploading) return;
    const all = Array.prototype.slice.call(fileList || []);
    if (!all.length) return;
    const skip = [];
    const byName = {};
    pendingFiles.forEach(function (item, i) {
      byName[String(item.name || "").toLowerCase()] = i;
    });
    const seenThis = {};
    all.forEach(function (f) {
      let name;
      try {
        name = sanitizeUploadName(f.name);
      } catch (_) {
        skip.push(f.name || "(无名)");
        return;
      }
      let key = name.toLowerCase();
      if (seenThis[key]) {
        const used = {};
        Object.keys(byName).forEach(function (k) {
          used[k] = true;
        });
        Object.keys(seenThis).forEach(function (k) {
          used[k] = true;
        });
        name = nextUniqueUploadName(name, used);
        key = name.toLowerCase();
        byName[key] = pendingFiles.length;
        seenThis[key] = true;
        pendingFiles.push({ file: f, name: name });
        return;
      }
      seenThis[key] = true;
      if (byName[key] >= 0) {
        pendingFiles[byName[key]].file = f;
      } else {
        byName[key] = pendingFiles.length;
        pendingFiles.push({ file: f, name: name });
      }
    });
    renderPending();
    if (!pendingFiles.length) {
      setMsg("没有可上传的镜像包（仅 zip / tar.gz / tgz / tar / iso）", "err");
      return;
    }
    setMsg("正在核对是否与已入库文件重名…", "run");
    const clashes = [];
    const seenClash = {};
    let storedNames = {};
    try {
      storedNames = await loadStoredNames();
    } catch (e) {
      setMsg("已加入待传，但没能核对已入库文件名：" + (e && e.message ? e.message : e), "err");
      return;
    }
    for (let i = 0; i < pendingFiles.length; i++) {
      const nm = pendingFiles[i].name;
      if (storedNames[String(nm).toLowerCase()] && !seenClash[String(nm).toLowerCase()]) {
        seenClash[String(nm).toLowerCase()] = true;
        clashes.push(nm);
      }
    }
    let text = "已加入待传 " + pendingFiles.length + " 个，请填写说明后点「确认上传」";
    if (skip.length) text += "；已跳过 " + skip.length + " 个非镜像文件";
    if (clashes.length) {
      text +=
        "。注意：与已入库同名 — " +
        clashes.slice(0, 5).join("、") +
        (clashes.length > 5 ? "…" : "") +
        "；确认上传时会建议改名（后缀不变），也可在列表中直接改文件名";
    }
    setMsg(text, "run");
  }

  async function confirmUpload() {
    if (uploading || !pendingFiles.length) return;
    const miss = missingRequired(formFields, formTags);
    if (miss.length) {
      setMsg("请选择必填项：" + miss.join("、"), "err");
      return;
    }
    for (let i = 0; i < pendingFiles.length; i++) {
      try {
        pendingFiles[i].name = sanitizeUploadName(pendingFiles[i].name);
      } catch (e) {
        setMsg(
          "请修正文件名：" + pendingFiles[i].name + "（" + (e && e.message ? e.message : e) + "）",
          "err"
        );
        renderPending();
        return;
      }
    }
    if (bar) bar.classList.add("on");
    if (fill) fill.style.width = "12%";
    setMsg("正在核对文件名…", "run");
    const confirmBtn = document.getElementById("uploadBtn");
    if (confirmBtn) confirmBtn.disabled = true;
    let storedNames = {};
    try {
      storedNames = await loadStoredNames();
    } catch (e) {
      if (bar) bar.classList.remove("on");
      if (confirmBtn) confirmBtn.disabled = !pendingFiles.length;
      setMsg("核对文件名失败：" + (e && e.message ? e.message : e), "err");
      return;
    }
    const used = {};
    const taken = Object.assign({}, storedNames);
    const rows = [];
    for (let i = 0; i < pendingFiles.length; i++) {
      const name = pendingFiles[i].name;
      const key = name.toLowerCase();
      if (used[key] || taken[key]) {
        try {
          const to = nextFreeUploadName(name, taken);
          used[to.toLowerCase()] = true;
          rows.push({ index: i, from: name, to: to });
        } catch (e) {
          if (bar) bar.classList.remove("on");
          if (confirmBtn) confirmBtn.disabled = !pendingFiles.length;
          setMsg(String(e && e.message ? e.message : e), "err");
          return;
        }
      } else {
        used[key] = true;
        taken[key] = true;
      }
    }
    if (rows.length) {
      if (!confirmSuggestedNames(rows)) {
        if (bar) bar.classList.remove("on");
        if (confirmBtn) confirmBtn.disabled = !pendingFiles.length;
        setMsg("已取消上传。请在列表中修改文件名，保证不与已入库或待传文件重复。", "");
        renderPending();
        return;
      }
      rows.forEach(function (r) {
        pendingFiles[r.index].name = r.to;
      });
      renderPending();
    }
    await uploadFiles(pendingFiles.slice());
  }

  if (drop) {
    drop.addEventListener("click", function () {
      if (uploading || !input) return;
      input.click();
    });
    drop.addEventListener("dragover", function (ev) {
      ev.preventDefault();
      drop.classList.add("drag");
    });
    drop.addEventListener("dragleave", function () {
      drop.classList.remove("drag");
    });
    drop.addEventListener("drop", function (ev) {
      ev.preventDefault();
      drop.classList.remove("drag");
      if (uploading) return;
      pickFiles(ev.dataTransfer && ev.dataTransfer.files);
    });
  }
  if (input) {
    input.addEventListener("change", function () {
      pickFiles(input.files);
      input.value = "";
    });
  }
  const confirmBtn = document.getElementById("uploadBtn");
  const clearPendingBtn = document.getElementById("clearPending");
  if (confirmBtn) confirmBtn.onclick = confirmUpload;
  if (clearPendingBtn) {
    clearPendingBtn.onclick = function () {
      if (uploading) return;
      pendingFiles = [];
      renderPending();
      setMsg("已清空待传列表", "");
    };
  }
  renderPending();
  if (replaceInput) {
    replaceInput.addEventListener("change", function () {
      const file = replaceInput.files && replaceInput.files[0];
      const name = replacingName;
      replaceInput.value = "";
      replacingName = "";
      if (!file || !name) return;
      if (!allowedName(file.name)) {
        const text = "更换失败：仅支持 zip / tar.gz / tgz / tar / iso";
        setReplaceMsg(text, "err");
        setMsg(text, "err");
        return;
      }
      let nextName = name;
      try {
        nextName = sanitizeUploadName(file.name);
      } catch (err) {
        const text = "更换失败：" + ((err && err.message) || "文件名无效");
        setReplaceMsg(text, "err");
        setMsg(text, "err");
        return;
      }
      const renaming = nextName.toLowerCase() !== name.toLowerCase();
      const storedAs = renaming ? nextName : name;
      const it = findImage(name);
      const fields = noteToFormFields(it && it.note);
      uploading = true;
      if (bar) bar.classList.add("on");
      if (replaceBar) replaceBar.classList.add("on");
      if (fill) fill.style.width = "0%";
      if (replaceFill) replaceFill.style.width = "0%";
      const label = renaming ? name + " → " + storedAs : name;
      const line = "正在更换 " + label + " …";
      setReplaceMsg(line, "run");
      setMsg(line, "run");
      uploadOne(file, fields, storedAs, true, function (stage) {
        const text = "正在更换 " + label + "：" + stage;
        setReplaceMsg(text, "run");
        setMsg(text, "run");
      }, renaming ? name : "")
        .then(function (result) {
          if (result.ok && renaming) delete selectedNames[name];
          const text = result.ok
            ? (renaming ? "已更换为 " : "已覆盖 ") + (result.name || storedAs) + "（" + formatSize(file.size) + "，说明保留）"
            : "更换失败：" + result.error;
          setReplaceMsg(text, result.ok ? "ok" : "err");
          setMsg(text, result.ok ? "ok" : "err");
          return loadImages();
        })
        .finally(function () {
          uploading = false;
          if (bar) bar.classList.remove("on");
          if (replaceBar) replaceBar.classList.remove("on");
        });
    });
  }
  function runImageSearch() {
    if (listPager) listPager.resetPage();
    clearPicks({ reload: true });
    loadImages();
  }
  if (searchBtn) {
    searchBtn.onclick = function () {
      runImageSearch();
    };
  }
  if (exportBtn) {
    exportBtn.onclick = function () {
      exportFilteredExcel();
    };
  }
  if (listEl) {
    listEl.addEventListener("change", function (ev) {
      const t = ev.target;
      if (!t || t.type !== "checkbox") return;
      if (t.hasAttribute("data-pick-group")) {
        const card = t.closest(".gcard");
        const boxes = card ? card.querySelectorAll("input[data-pick]") : [];
        const want = !!t.checked;
        boxes.forEach(function (box) {
          const name = pickNameFromBox(box);
          if (want) {
            if (setPicked(name, true)) box.checked = true;
            else box.checked = isPicked(name);
          } else {
            setPicked(name, false);
            box.checked = false;
          }
        });
        syncBatchBar();
        return;
      }
      if (!t.hasAttribute("data-pick")) return;
      const name = pickNameFromBox(t);
      if (!setPicked(name, t.checked)) t.checked = isPicked(name);
      syncBatchBar();
    });
  }
  const selectPage = document.getElementById("imgSelectPage");
  if (selectPage) {
    selectPage.addEventListener("change", function () {
      selectAllFiltered(!!selectPage.checked);
    });
  }
  const batchClear = document.getElementById("imgBatchClear");
  if (batchClear) {
    batchClear.onclick = function () {
      clearPicks();
    };
  }
  const batchDl = document.getElementById("imgBatchDl");
  if (batchDl) {
    batchDl.onclick = function () {
      downloadPicked();
    };
  }
  const packRetryBtns = document.querySelectorAll("[data-pack-retry]");
  packRetryBtns.forEach(function (btn) {
    btn.onclick = function () {
      const fileId = btn.getAttribute("data-file-id");
      const fileGuid = btn.getAttribute("data-guid");
      if (!fileId || !fileGuid) return;
      frsDownload(fileId, fileGuid, btn.getAttribute("data-filename")).catch(function (err) {
        setBatchMsg((err && err.message) || "重新下载失败", "err");
      });
    };
  });
  const packToastClose = document.getElementById("imgPackToastClose");
  if (packToastClose) {
    packToastClose.onclick = function () {
      dismissPackToast();
    };
  }
  const batchDel = document.getElementById("imgBatchDel");
  if (batchDel) {
    batchDel.onclick = function () {
      deletePicked();
    };
  }
  if (filter) {
    filter.addEventListener("keydown", function (ev) {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      runImageSearch();
    });
  }
  ["imgDateFrom", "imgDateTo"].forEach(function (id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("change", function () {
      runImageSearch();
    });
  });
  const sortAddBtn = document.getElementById("imgSortAdd");
  if (sortAddBtn) {
    sortAddBtn.addEventListener("click", function () {
      addSortKey();
    });
  }
  const sortFieldSel = document.getElementById("imgSortField");
  if (sortFieldSel) {
    sortFieldSel.addEventListener("keydown", function (ev) {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      addSortKey();
    });
  }
  const sortChipBox = document.getElementById("imgSortChips");
  if (sortChipBox) {
    sortChipBox.addEventListener("click", function (ev) {
      const btn = ev.target && ev.target.closest ? ev.target.closest("[data-drop-sort]") : null;
      if (!btn) return;
      dropSortKey(btn.getAttribute("data-drop-sort"));
    });
  }
  if (filterKindSel) {
    filterKindSel.addEventListener("change", function () {
      renderFilterValSelect();
    });
  }
  if (filterValSel) {
    filterValSel.addEventListener("keydown", function (ev) {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      addFilterCond();
    });
  }
  if (filterAddBtn) {
    filterAddBtn.addEventListener("click", function () {
      addFilterCond();
    });
  }
  if (tagSelectBox) {
    tagSelectBox.addEventListener("click", function (ev) {
      const btn = ev.target && ev.target.closest ? ev.target.closest("[data-drop-filter]") : null;
      if (!btn) return;
      dropFilterCond(btn.getAttribute("data-drop-filter"));
    });
  }
  const cancelBtn = document.getElementById("noteCancel");
  const saveBtn = document.getElementById("noteSave");
  if (cancelBtn) cancelBtn.onclick = closeNoteModal;
  if (saveBtn) saveBtn.onclick = saveNoteModal;
  if (modal) {
    modal.addEventListener("click", function (ev) {
      if (ev.target === modal) closeNoteModal();
    });
  }
  bindComboDismiss();
  bindFilterValCombo();
  bindTagManager(document.getElementById("noteTagPicker"));
  bindTagManager(document.getElementById("editTagPicker"));
  bindTagPicker(document.getElementById("noteTagPicker"));
  bindTagPicker(document.getElementById("editTagPicker"));
  renderAllTagEditors();

  // author:AI_orion 上传镜像 / 镜像检索 两个页签
  const TAB_KEY = "aibot-onsite-images:tab";

  function currentPageTab() {
    const on = document.querySelector(".page-tab.on");
    return on && on.getAttribute("data-tab") === "search" ? "search" : "upload";
  }

  function resetSearchFilters() {
    // author:AI_orion 切走检索页签时清掉说明/时间/标签，避免切回仍带着上次条件
    if (filter) filter.value = "";
    const fromEl = document.getElementById("imgDateFrom");
    const toEl = document.getElementById("imgDateTo");
    if (fromEl) fromEl.value = "";
    if (toEl) toEl.value = "";
    filterConds = [];
    sortKeys = [];
    filterTags = {};
    if (filterKindSel) filterKindSel.value = "";
    renderFilterKindSelect();
    renderFilterValSelect();
    renderFilterChips();
    renderSortSelects();
    if (listPager) listPager.resetPage();
    closeAllCombos();
    clearPicks({ reload: true });
  }

  function setPageTab(tab, opts) {
    tab = tab === "search" ? "search" : "upload";
    const prev = currentPageTab();
    const switched = prev !== tab;
    document.querySelectorAll(".page-tab").forEach(function (btn) {
      btn.classList.toggle("on", btn.getAttribute("data-tab") === tab);
    });
    document.querySelectorAll(".tab-pane").forEach(function (pane) {
      pane.classList.toggle("on", pane.getAttribute("data-pane") === tab);
    });
    try {
      localStorage.setItem(TAB_KEY, tab);
    } catch (_) {}
    const hash = tab === "search" ? "#search" : "#upload";
    if (location.hash !== hash) {
      try {
        history.replaceState(null, "", location.pathname + location.search + hash);
      } catch (_) {}
    }
    if (switched && !(opts && opts.keepFilters) && (prev === "search" || tab === "search")) {
      if (!packSessionLive) resetSearchFilters();
    }
    if (tab === "search" && !(opts && opts.skipLoad)) loadImages();
  }
  document.querySelectorAll(".page-tab").forEach(function (btn) {
    btn.onclick = function () {
      setPageTab(btn.getAttribute("data-tab"));
    };
  });

  loadStatus();
  let startTab = "upload";
  let editName = "";
  try {
    editName = new URLSearchParams(location.search).get("edit") || "";
    if (editName) startTab = "search";
    else if (location.hash === "#search") startTab = "search";
    else if (location.hash === "#upload") startTab = "upload";
    else startTab = localStorage.getItem(TAB_KEY) === "search" ? "search" : "upload";
  } catch (_) {}
  setPageTab(startTab, { skipLoad: true });
  loadImages().then(function () {
    if (editName) openNoteModal(editName);
    resumePackJobIfAny();
  });
})();
