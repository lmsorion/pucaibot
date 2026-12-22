/* author:AI_orion 镜像文件直连 frs：准备阶段的 guid 要原样放进 X-Pucaibot-Guid。 */
(function () {
  function guid() {
    var bytes = new Uint8Array(16);
    if (window.crypto && crypto.getRandomValues) crypto.getRandomValues(bytes);
    else for (var i = 0; i < 16; i++) bytes[i] = Math.floor(Math.random() * 256);
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    var hex = [];
    for (i = 0; i < 16; i++) hex.push((bytes[i] + 256).toString(16).slice(1));
    return hex.join("");
  }

  function authHeaders(extra) {
    var headers = extra || {};
    var token = "";
    try {
      token = localStorage.getItem("pucaibot.token") || "";
    } catch (e) {}
    if (token) headers.Authorization = "Bearer " + token;
    return headers;
  }

  function readError(resp) {
    return resp.text().then(function (text) {
      var detail = resp.statusText || "请求失败";
      try {
        var data = JSON.parse(text);
        detail = data.detail || (data.error && data.error.message) || detail;
      } catch (e) {}
      if (detail && typeof detail === "object") detail = detail.message || "请求失败";
      return detail;
    });
  }

  function download(fileId, fileGuid, filename) {
    // author:AI_orion 交给浏览器按 Content-Length 写盘，进度走完文件才在下载目录里
    var a = document.createElement("a");
    a.href = "/frs/files/" + encodeURIComponent(fileId) + "/" + encodeURIComponent(fileGuid);
    a.setAttribute("download", filename || "download");
    document.body.appendChild(a);
    a.click();
    setTimeout(function () {
      a.remove();
    }, 60000);
    return Promise.resolve();
  }

  function downloadDoc(docId, filename, ticketUrl) {
    // author:AI_orion 知识文档和工具包先申请临时文件，再直连 frs 下载
    var fileGuid = guid();
    return fetch(ticketUrl || "/api/knowledge/download-tickets", {
      method: "POST",
      credentials: "same-origin",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ guid: fileGuid, doc_id: docId }),
    }).then(function (resp) {
      if (!resp.ok) {
        return readError(resp).then(function (detail) {
          throw new Error(detail);
        });
      }
      return resp.json();
    }).then(function (data) {
      return download(data.file_id, data.guid || fileGuid, data.filename || filename);
    });
  }

  function downloadName(name) {
    var fileGuid = guid();
    return fetch("/api/onsite/images/download-tickets", {
      method: "POST",
      credentials: "same-origin",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ guid: fileGuid, name: name }),
    }).then(function (resp) {
      if (!resp.ok) {
        return readError(resp).then(function (detail) {
          throw new Error(detail);
        });
      }
      return resp.json();
    }).then(function (data) {
      return download(data.file_id, data.guid || fileGuid, data.filename || name);
    });
  }

  function putFile(fileGuid, file, onProgress) {
    return new Promise(function (resolve, reject) {
      var xhr = new XMLHttpRequest();
      xhr.open("PUT", "/frs/uploads");
      xhr.withCredentials = true;
      xhr.setRequestHeader("X-Pucaibot-Guid", fileGuid);
      var token = "";
      try {
        token = localStorage.getItem("pucaibot.token") || "";
      } catch (e) {}
      if (token) xhr.setRequestHeader("Authorization", "Bearer " + token);
      xhr.upload.onprogress = function (ev) {
        if (onProgress && ev.lengthComputable) onProgress(Math.round((ev.loaded / ev.total) * 100));
      };
      xhr.upload.onload = function () {
        if (onProgress) onProgress(100);
      };
      xhr.onload = function () {
        if (xhr.status >= 200 && xhr.status < 300) resolve();
        else {
          var detail = xhr.statusText || "上传失败";
          try {
            var data = JSON.parse(xhr.responseText || "{}");
            detail = data.detail || (data.error && data.error.message) || detail;
          } catch (e) {}
          reject(new Error(typeof detail === "string" ? detail : "上传失败"));
        }
      };
      xhr.onerror = function () {
        reject(new Error("网络错误"));
      };
      xhr.send(file);
    });
  }

  var waiters = {};
  var socket;

  function ensureSocket() {
    if (socket && socket.readyState <= 1) return;
    var proto = location.protocol === "https:" ? "wss://" : "ws://";
    socket = new WebSocket(proto + location.host + "/ws");
    socket.onopen = function () {
      socket.send(JSON.stringify({ type: "auth" }));
    };
    socket.onmessage = function (ev) {
      var frame = {};
      try {
        frame = JSON.parse(ev.data);
      } catch (e) {
        return;
      }
      var payload = frame.payload || {};
      var waiter = waiters[payload.guid];
      if (!waiter) return;
      if (frame.type === waiter.doneType || frame.type === waiter.failType) waiter.call(frame);
    };
    socket.onclose = function () {
      socket = null;
    };
  }

  function waitUpload(fileGuid, options) {
    // author:AI_orion 默认仍等镜像入库；工具和文档传入自己的事件名和状态地址
    var opts = options || {};
    var doneType = opts.doneType || "onsite.upload.done";
    var failType = opts.failType || "onsite.upload.failed";
    var pollUrl = opts.pollUrl || "/api/onsite/images/upload-tickets/" + encodeURIComponent(fileGuid);
    ensureSocket();
    return new Promise(function (resolve, reject) {
      var timer = setTimeout(function () {
        delete waiters[fileGuid];
        reject(new Error("等待入库结果超时"));
      }, opts.timeout || 120000);
      function finish(err, payload) {
        if (!waiters[fileGuid]) return;
        delete waiters[fileGuid];
        clearTimeout(timer);
        if (err) reject(err);
        else resolve(payload || {});
      }
      waiters[fileGuid] = {
        doneType: doneType,
        failType: failType,
        call: function (frame) {
          if (frame.type === failType) finish(new Error((frame.payload && frame.payload.message) || "入库失败"));
          else finish(null, frame.payload);
        },
      };
      function poll() {
        if (!waiters[fileGuid]) return;
        fetch(pollUrl, {
          credentials: "same-origin",
          headers: authHeaders({}),
        })
          .then(function (resp) {
            return resp.ok ? resp.json() : null;
          })
          .then(function (data) {
            if (!data) return;
            if (data.status === "done") finish(null, data);
            else if (data.status === "failed") finish(new Error(data.message || "入库失败"));
          })
          .catch(function () {});
        setTimeout(poll, 1000);
      }
      setTimeout(poll, 400);
    });
  }

  document.addEventListener("click", function (ev) {
    var docNode = ev.target;
    while (docNode && docNode !== document) {
      if (docNode.getAttribute && (docNode.getAttribute("data-frs-doc") || docNode.getAttribute("data-frs-tool"))) break;
      docNode = docNode.parentNode;
    }
    if (docNode && docNode.getAttribute && (docNode.getAttribute("data-frs-doc") || docNode.getAttribute("data-frs-tool"))) {
      var docId = docNode.getAttribute("data-frs-tool") || docNode.getAttribute("data-frs-doc") || "";
      var ticketUrl = docNode.getAttribute("data-frs-tool") ? "/api/toolpackage/download-tickets" : "/api/knowledge/download-tickets";
      if (!docId || docNode.getAttribute("data-busy") === "1") return;
      ev.preventDefault();
      docNode.setAttribute("data-busy", "1");
      var label = docNode.textContent;
      var icon = docNode.getAttribute("data-frs-icon") === "1";
      if (!icon) docNode.textContent = "准备中…";
      downloadDoc(docId, docNode.getAttribute("data-filename") || "", ticketUrl).catch(function (err) {
        window.alert((err && err.message) || "下载失败");
      }).then(function () {
        docNode.removeAttribute("data-busy");
        if (!icon) docNode.textContent = label;
      });
      return;
    }
  });

  document.addEventListener("click", function (ev) {
    var node = ev.target;
    while (node && node !== document) {
      if (node.getAttribute && node.getAttribute("data-frs-name")) break;
      node = node.parentNode;
    }
    if (!node || !node.getAttribute) return;
    ev.preventDefault();
    var name = decodeURIComponent(node.getAttribute("data-frs-name") || "");
    if (!name || node.getAttribute("data-busy") === "1") return;
    node.setAttribute("data-busy", "1");
    downloadName(name)
      .catch(function (err) {
        window.alert((err && err.message) || "下载失败");
      })
      .then(function () {
        node.removeAttribute("data-busy");
      });
  });

  window.frsNewGuid = guid;
  window.frsDownload = download;
  window.frsDownloadDoc = downloadDoc;
  window.frsDownloadName = downloadName;
  window.frsPutFile = putFile;
  window.frsWaitUpload = waitUpload;
})();
