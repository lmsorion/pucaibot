// author:AI_orion 文档/工具包列表分页：默认每页 10；上一页/下一页 + 页码键
(function (global) {
  var PAGE_SIZE_OPTIONS = [10, 20, 50];
  var DEFAULT_PAGE_SIZE = 10;

  function clampPageSize(raw) {
    var n = parseInt(raw, 10);
    if (!PAGE_SIZE_OPTIONS.some(function (x) {
      return x === n;
    })) {
      return DEFAULT_PAGE_SIZE;
    }
    return n;
  }

  // author:AI_orion 生成页码窗口：首尾保留，中间用省略号（最多约 7 个槽位）
  function pageWindow(cur, pages) {
    if (pages <= 0) return [];
    if (pages <= 7) {
      var all = [];
      for (var i = 1; i <= pages; i++) all.push(i);
      return all;
    }
    var set = {};
    [1, 2, pages - 1, pages, cur - 1, cur, cur + 1].forEach(function (p) {
      if (p >= 1 && p <= pages) set[p] = true;
    });
    var keys = Object.keys(set)
      .map(function (x) {
        return parseInt(x, 10);
      })
      .sort(function (a, b) {
        return a - b;
      });
    var out = [];
    var prev = 0;
    keys.forEach(function (p) {
      if (prev && p - prev > 1) out.push(null);
      out.push(p);
      prev = p;
    });
    return out;
  }

  function pagesFromData(data) {
    // author:AI_orion 兼容未返回 pages 的旧接口：用 total / page_size，必要时用 has_more 补一页
    var size = clampPageSize(data && data.page_size);
    var total = parseInt(data && data.total, 10);
    if (isNaN(total) || total < 0) total = 0;
    var pages = data && data.pages != null ? parseInt(data.pages, 10) || 0 : 0;
    if (pages < 1 && total > 0 && size > 0) {
      pages = Math.ceil(total / size);
    }
    if (data && data.has_more) {
      var cur = parseInt(data.page, 10) || 1;
      if (pages < cur + 1) pages = cur + 1;
    }
    return pages;
  }

  function createListPager(opts) {
    var state = {
      page: 1,
      pageSize: DEFAULT_PAGE_SIZE,
      pages: 0,
    };
    var rootId = opts.rootId;
    var onChange = typeof opts.onChange === "function" ? opts.onChange : function () {};
    var showPageKeys = opts.pageKeys !== false;

    function $(id) {
      return document.getElementById(id);
    }

    function goPage(p) {
      var pages = state.pages || 0;
      var next = parseInt(p, 10);
      if (!pages || isNaN(next) || next < 1 || next > pages || next === state.page) return;
      state.page = next;
      onChange();
    }

    function jumpFromInput() {
      var el = $(rootId + "Jump");
      if (!el) return;
      goPage(el.value);
      el.value = String(state.page);
    }

    function ensureDom() {
      var root = $(rootId);
      if (!root || root.getAttribute("data-ready") === "1") return root;
      root.className = (root.className ? root.className + " " : "") + "list-pager";
      root.innerHTML =
        '<div class="list-pager-left">' +
        '<label class="list-pager-size">每页 ' +
        '<select id="' +
        rootId +
        'Size">' +
        PAGE_SIZE_OPTIONS.map(function (n) {
          return (
            '<option value="' +
            n +
            '"' +
            (n === state.pageSize ? " selected" : "") +
            ">" +
            n +
            "</option>"
          );
        }).join("") +
        "</select> 条</label>" +
        '<span class="hint" id="' +
        rootId +
        'Hint"></span>' +
        "</div>" +
        '<div class="list-pager-right">' +
        '<button class="btn sm" type="button" id="' +
        rootId +
        'Prev">上一页</button>' +
        (showPageKeys
          ? '<span class="list-pager-pages" id="' +
            rootId +
            'Pages" role="navigation" aria-label="页码"></span>'
          : "") +
        '<span class="list-pager-info" id="' +
        rootId +
        'Info">当前第 1 / 1 页</span>' +
        '<button class="btn sm" type="button" id="' +
        rootId +
        'Next">下一页</button>' +
        '<label class="list-pager-jump">跳至 <input id="' +
        rootId +
        'Jump" type="number" min="1" step="1" inputmode="numeric" /> 页</label>' +
        '<button class="btn sm" type="button" id="' +
        rootId +
        'Go">跳转</button>' +
        "</div>";
      root.setAttribute("data-ready", "1");

      var sizeEl = $(rootId + "Size");
      if (sizeEl) {
        sizeEl.value = String(state.pageSize);
        sizeEl.addEventListener("change", function () {
          state.pageSize = clampPageSize(sizeEl.value);
          state.page = 1;
          onChange();
        });
      }
      var prev = $(rootId + "Prev");
      if (prev) {
        prev.addEventListener("click", function () {
          if (state.page > 1) {
            state.page -= 1;
            onChange();
          }
        });
      }
      var next = $(rootId + "Next");
      if (next) {
        next.addEventListener("click", function () {
          if (state.pages > 0 && state.page < state.pages) {
            state.page += 1;
            onChange();
          }
        });
      }
      var pagesEl = $(rootId + "Pages");
      if (pagesEl) {
        pagesEl.addEventListener("click", function (ev) {
          var t = ev.target;
          if (!t || !t.getAttribute) return;
          var p = t.getAttribute("data-page");
          if (p) goPage(p);
        });
      }
      var jumpEl = $(rootId + "Jump");
      if (jumpEl) {
        jumpEl.addEventListener("keydown", function (ev) {
          if (ev.key !== "Enter") return;
          ev.preventDefault();
          jumpFromInput();
        });
      }
      var goBtn = $(rootId + "Go");
      if (goBtn) {
        goBtn.addEventListener("click", function () {
          jumpFromInput();
        });
      }
      return root;
    }

    function renderPageKeys(cur, pages) {
      var pagesEl = $(rootId + "Pages");
      if (!pagesEl || !showPageKeys) return;
      if (pages <= 0) {
        pagesEl.innerHTML = "";
        return;
      }
      pagesEl.innerHTML = pageWindow(cur, pages)
        .map(function (p) {
          if (p == null) {
            return '<span class="list-pager-ellipsis">…</span>';
          }
          var active = p === cur ? " active" : "";
          return (
            '<button class="btn sm list-pager-page' +
            active +
            '" type="button" data-page="' +
            p +
            '"' +
            (p === cur ? ' aria-current="page"' : "") +
            ">" +
            p +
            "</button>"
          );
        })
        .join("");
    }

    function applyQuery(params) {
      params.set("page", String(state.page));
      params.set("page_size", String(state.pageSize));
    }

    function resetPage() {
      state.page = 1;
    }

    function syncFromResponse(data) {
      ensureDom();
      if (data && data.page != null) {
        var p = parseInt(data.page, 10);
        if (p >= 1) state.page = p;
      }
      if (data && data.page_size != null) {
        state.pageSize = clampPageSize(data.page_size);
        var sizeEl = $(rootId + "Size");
        if (sizeEl) sizeEl.value = String(state.pageSize);
      }
      var pages = pagesFromData(data);
      var cur = state.page;
      if (pages > 0 && cur > pages) cur = pages;
      if (cur < 1) cur = 1;
      state.page = cur;
      state.pages = pages;

      var info = $(rootId + "Info");
      if (info) {
        info.textContent =
          pages > 0 ? "当前第 " + cur + " / " + pages + " 页" : "当前第 0 / 0 页";
      }
      renderPageKeys(cur, pages);
      var prev = $(rootId + "Prev");
      if (prev) prev.disabled = !(pages > 0 && cur > 1);
      var next = $(rootId + "Next");
      if (next) next.disabled = !(pages > 0 && cur < pages);
      var jumpEl = $(rootId + "Jump");
      if (jumpEl) {
        jumpEl.value = pages > 0 ? String(cur) : "";
        jumpEl.max = pages > 0 ? String(pages) : "1";
        jumpEl.disabled = pages < 1;
      }
      var goBtn = $(rootId + "Go");
      if (goBtn) goBtn.disabled = pages < 1;
      return {
        page: cur,
        pageSize: state.pageSize,
        pages: pages,
        count: data && data.count != null ? data.count : 0,
        total: data && data.total != null ? data.total : 0,
        pageItems: data && data.docs ? data.docs.length : 0,
      };
    }

    function setHint(text) {
      ensureDom();
      var hint = $(rootId + "Hint");
      if (hint) hint.textContent = text || "";
    }

    ensureDom();
    return {
      applyQuery: applyQuery,
      resetPage: resetPage,
      syncFromResponse: syncFromResponse,
      setHint: setHint,
      getPage: function () {
        return state.page;
      },
      getPageSize: function () {
        return state.pageSize;
      },
    };
  }

  global.AibotListPager = {
    create: createListPager,
    DEFAULT_PAGE_SIZE: DEFAULT_PAGE_SIZE,
    PAGE_SIZE_OPTIONS: PAGE_SIZE_OPTIONS,
    pagesFromData: pagesFromData,
  };
})(window);
