const App = {
  state: { currentUser: null, services: [], staffList: [], orders: [] },
  activeTab: "catalog",
  gameFilter: "全部",
  typeFilter: "全部",
  modalHandler: null,
};

const centToYuan = (c) => (Number(c || 0) / 100).toFixed(2);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));

function showToast(msg, isErr = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = "toast " + (isErr ? "err" : "ok");
}

async function fetchState() {
  const res = await fetch("/api/state");
  const json = await res.json();
  if (json.ok) {
    App.state = json.state;
    syncDefaultTab();
    render();
  }
}

async function postAction(action, payload = {}) {
  const res = await fetch("/api/action", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, payload }),
  });
  const json = await res.json();
  if (!json.ok) {
    return { ok: false, message: json.message || "操作失败" };
  }
  App.state = json.state;
  syncDefaultTab();
  render();
  if (json.message) showToast(json.message, false);
  return { ok: true, message: json.message, data: json.data };
}

function syncDefaultTab() {
  const role = App.state.currentUser?.role;
  const allowed = !role
    ? ["catalog"]
    : role === "CUSTOMER"
    ? ["catalog", "orders"]
    : role === "STAFF"
    ? ["staff", "catalog"]
    : ["admin", "catalog"];
  if (!allowed.includes(App.activeTab)) {
    App.activeTab = allowed[0];
  }
}

function openModal(title, bodyHtml, onSubmit) {
  document.getElementById("modalTitle").textContent = title;
  document.getElementById("modalBody").innerHTML = bodyHtml;
  const errBox = document.getElementById("modalErr");
  errBox.classList.add("hidden");
  errBox.textContent = "";
  App.modalHandler = onSubmit;
  document.getElementById("modal").showModal();
}

function showModalErr(msg) {
  const errBox = document.getElementById("modalErr");
  errBox.textContent = msg;
  errBox.classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modal").close();
}

function render() {
  const user = App.state.currentUser;
  const roleLabel = user ? `${user.display_name}（${user.role}）` : "游客（未登录）";
  document.getElementById("roleBadge").textContent = roleLabel;
  document.getElementById("btnLogout").classList.toggle("hidden", !user);

  const tabsEl = document.getElementById("tabs");
  const tabs = !user
    ? [{ id: "catalog", label: "服务目录" }]
    : user.role === "CUSTOMER"
    ? [{ id: "catalog", label: "服务目录与下单" }, { id: "orders", label: "我的订单" }]
    : user.role === "STAFF"
    ? [{ id: "staff", label: "接单工作台" }, { id: "catalog", label: "服务目录（只读）" }]
    : [{ id: "admin", label: "店方管理工作台" }, { id: "catalog", label: "服务目录" }];

  tabsEl.innerHTML = tabs
    .map((t) => `<button class="tab ${App.activeTab === t.id ? "active" : ""}" data-tab="${t.id}">${t.label}</button>`)
    .join("");
  tabsEl.querySelectorAll("[data-tab]").forEach((b) => {
    b.onclick = () => {
      App.activeTab = b.dataset.tab;
      render();
    };
  });

  const root = document.getElementById("viewRoot");
  if (App.activeTab === "catalog") root.innerHTML = renderCatalog();
  else if (App.activeTab === "orders") root.innerHTML = renderCustomerOrders();
  else if (App.activeTab === "staff") root.innerHTML = renderStaffView();
  else root.innerHTML = renderAdminView();

  bindViewEvents();
}

function renderCatalog() {
  const games = ["全部", ...new Set(App.state.services.map((s) => s.game_name))];
  const types = ["全部", "按时陪玩", "按局陪玩", "目标代练"];
  const list = App.state.services.filter(
    (s) =>
      (App.gameFilter === "全部" || s.game_name === App.gameFilter) &&
      (App.typeFilter === "全部" || s.service_type === App.typeFilter)
  );
  const role = App.state.currentUser?.role;
  return `
    <div class="filter-row">
      <label>游戏：<select id="fGame">${games.map((g) => `<option ${App.gameFilter === g ? "selected" : ""}>${esc(g)}</option>`).join("")}</select></label>
      <label>类型：<select id="fType">${types.map((t) => `<option ${App.typeFilter === t ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></label>
      ${role === "ADMIN" ? `<button class="primary" id="btnNewService">新增服务项目</button>` : ""}
    </div>
    <div class="grid">
      ${list
        .map(
          (s) => `
        <div class="card">
          <h3>${esc(s.service_name)}</h3>
          <div class="meta">${esc(s.game_name)} · ${esc(s.service_type)} · ${s.is_on_sale ? "在售" : "已下架"}</div>
          <div class="meta">定价：${s.service_type === "目标代练" ? "定制整单报价" : `${centToYuan(s.unit_price_cent)} 元 / ${esc(s.billing_unit)}`}</div>
          <div class="actions">
            ${
              role === "ADMIN"
                ? `<button data-edit-svc="${s.service_id}">编辑/上下架</button>`
                : s.service_type === "目标代练"
                ? `<button class="primary" data-custom-svc="${s.service_id}">定制代练询价</button>`
                : `<button class="primary" data-fixed-svc="${s.service_id}">立即下单</button>`
            }
          </div>
        </div>`
        )
        .join("")}
    </div>`;
}

function orderCommonCard(o, extraButtons = "") {
  const curStaff = o.assignments.find((a) => a.status === "已接受" || a.status === "待答复");
  return `
    <div class="card">
      <h3>${esc(o.order_id)} · ${esc(o.service_name_snap)} <span class="status">${esc(o.status)}</span></h3>
      <div class="meta">顾客：${esc(o.customer_name)} · 游戏：${esc(o.game_name)}（${esc(o.service_type)}）</div>
      <div class="meta">单价快照：${centToYuan(o.unit_price_cent_snap)} 元 · 已确认总额：<b>${centToYuan(o.confirmed_amount_cent)} 元</b></div>
      ${
        o.order_type === "PLAY"
          ? `<div class="meta">约定数量：${o.agreed_qty} ${esc(o.billing_unit)} · 已登记有效量：${o.completed_qty} · 时段：${esc(o.slot_key)}</div>`
          : `<div class="meta">代练目标：${esc(o.target_desc)} · 截止：${esc(o.deadline_at)}</div>`
      }
      <div class="meta">当前负责人：${curStaff ? `${esc(curStaff.staff_name)}（${esc(curStaff.status)}）` : "暂无"}</div>
      ${
        o.assignments.length
          ? `<div class="list-block"><b>派单轮次：</b><br>${o.assignments
              .map((a) => `第${a.round_no}轮 ${esc(a.staff_name)} - ${esc(a.status)}${a.reply_note ? `（${esc(a.reply_note)}）` : ""}`)
              .join("<br>")}</div>`
          : ""
      }
      ${
        o.fee_changes.length
          ? `<div class="list-block"><b>追加记录：</b><br>${o.fee_changes
              .map((f) => `#${f.change_id} +${f.add_qty}（+${centToYuan(f.add_amount_cent)}元）· ${f.is_effective ? "已生效" : "待确认（未改总额）"}`)
              .join("<br>")}</div>`
          : ""
      }
      ${
        o.task_items.length
          ? `<div class="list-block"><b>任务项：</b><br>${o.task_items
              .map((t) => `${t.is_done ? "[已完成]" : "[未完成]"} ${esc(t.title)}`)
              .join("<br>")}</div>`
          : ""
      }
      ${
        o.objections.length
          ? `<div class="list-block"><b>异议记录：</b><br>${o.objections
              .map((ob) => `${esc(ob.status)}：${esc(ob.detail)}${ob.reason ? ` ｜ 裁定：${esc(ob.reason)}` : ""}`)
              .join("<br>")}</div>`
          : ""
      }
      ${o.review ? `<div class="list-block"><b>评价：</b>${o.review.score}星 - ${esc(o.review.content)}</div>` : ""}
      <div class="actions">${extraButtons}</div>
    </div>`;
}

function renderCustomerOrders() {
  if (!App.state.orders.length) return `<div class="card">暂无订单，请前往服务目录发起下单。</div>`;
  return `<div class="grid">${App.state.orders
    .map((o) => {
      const btns = [];
      if (o.status === "待顾客确认") {
        btns.push(`<button class="primary" data-quote-ok="${o.order_id}">接受报价</button>`);
        btns.push(`<button class="danger" data-quote-no="${o.order_id}">拒绝报价</button>`);
      }
      if (["待报价", "待顾客确认", "待派单", "待接单"].includes(o.status)) {
        btns.push(`<button class="danger" data-cancel="${o.order_id}">取消订单</button>`);
      }
      if (o.order_type === "PLAY" && o.status === "进行中") {
        btns.push(`<button data-add-fee="${o.order_id}">申请追加</button>`);
      }
      o.fee_changes
        .filter((f) => !f.is_effective && !f.customer_confirmed_at)
        .forEach((f) => btns.push(`<button class="primary" data-confirm-fc="${f.change_id}">确认追加 #${f.change_id}</button>`));
      if (o.status === "待确认") {
        btns.push(`<button class="primary" data-confirm-done="${o.order_id}">确认完成</button>`);
        btns.push(`<button class="danger" data-raise-obj="${o.order_id}">提出异议</button>`);
      }
      if (o.status === "已完成" && !o.review) {
        btns.push(`<button class="primary" data-review="${o.order_id}">提交评价</button>`);
      }
      return orderCommonCard(o, btns.join(""));
    })
    .join("")}</div>`;
}

function renderStaffView() {
  if (!App.state.orders.length) return `<div class="card">当前暂无指派给您的订单。</div>`;
  return `<div class="grid">${App.state.orders
    .map((o) => {
      const btns = [];
      if (o.status === "待接单") {
        btns.push(`<button class="primary" data-accept="${o.order_id}">接受指派</button>`);
        btns.push(`<button class="danger" data-reject="${o.order_id}">拒绝指派</button>`);
      }
      if (o.status === "进行中") {
        if (o.order_type === "PLAY") {
          btns.push(`<button data-progress="${o.order_id}">登记有效服务量</button>`);
          o.fee_changes
            .filter((f) => !f.is_effective && !f.staff_confirmed_at)
            .forEach((f) => btns.push(`<button class="primary" data-confirm-fc="${f.change_id}">确认可追加 #${f.change_id}</button>`));
        } else {
          o.task_items.forEach((t) =>
            btns.push(`<button data-task="${o.order_id}:${t.task_id}:${t.is_done ? 0 : 1}">${t.is_done ? "撤销" : "完成"}：${esc(t.title)}</button>`)
          );
        }
        btns.push(`<button class="primary" data-submit-res="${o.order_id}">提交服务结果</button>`);
      }
      return orderCommonCard(o, btns.join(""));
    })
    .join("")}</div>`;
}

function renderAdminView() {
  if (!App.state.orders.length) return `<div class="card">暂无订单。</div>`;
  return `<div class="grid">${App.state.orders
    .map((o) => {
      const btns = [];
      if (o.status === "待报价") btns.push(`<button class="primary" data-quote="${o.order_id}">提交整单报价</button>`);
      if (o.status === "待派单") btns.push(`<button class="primary" data-dispatch="${o.order_id}">指派接单人员</button>`);
      if (o.status === "进行中" && o.order_type === "BOOST") btns.push(`<button data-handover="${o.order_id}">换人交接</button>`);
      if (o.status === "异议处理中") btns.push(`<button class="primary" data-resolve-obj="${o.order_id}">裁定异议</button>`);
      if (["待报价", "待顾客确认", "待派单", "待接单", "进行中"].includes(o.status)) {
        btns.push(`<button class="danger" data-cancel="${o.order_id}">店方取消</button>`);
      }
      return orderCommonCard(o, btns.join(""));
    })
    .join("")}</div>`;
}

function bindViewEvents() {
  const fGame = document.getElementById("fGame");
  const fType = document.getElementById("fType");
  if (fGame) fGame.onchange = () => { App.gameFilter = fGame.value; render(); };
  if (fType) fType.onchange = () => { App.typeFilter = fType.value; render(); };

  document.querySelectorAll("[data-fixed-svc]").forEach((b) => {
    b.onclick = () => {
      if (!App.state.currentUser) { showToast("请先登录顾客账号后再下单。", true); return; }
      const sid = Number(b.dataset.fixedSvc);
      openModal(
        "固定服务下单",
        `<div class="form-group"><label>数量（小时/局）</label><input id="mQty" type="number" value="2" min="1"></div>
         <div class="form-group"><label>预约时段</label><select id="mSlot">
           <option value="2026-12-27_19:00">2026-12-27 19:00</option>
           <option value="2026-12-27_20:00">2026-12-27 20:00</option>
           <option value="2026-12-27_21:00">2026-12-27 21:00</option>
         </select></div>
         <div class="form-group"><label>备注</label><input id="mNote" value="语音沟通排位"></div>`,
        async () => {
          const r = await postAction("createFixedOrder", {
            service_id: sid,
            qty: Number(document.getElementById("mQty").value),
            slot_key: document.getElementById("mSlot").value,
            note: document.getElementById("mNote").value,
          });
          if (r.ok) closeModal(); else showModalErr(r.message);
        }
      );
    };
  });

  document.querySelectorAll("[data-custom-svc]").forEach((b) => {
    b.onclick = () => {
      if (!App.state.currentUser) { showToast("请先登录顾客账号后再询价。", true); return; }
      const sid = Number(b.dataset.customSvc);
      openModal(
        "提交定制代练询价",
        `<div class="form-group"><label>代练目标说明</label><input id="mTarget" placeholder="如：黑鹰冲刺三角洲巅峰 / 3x3任务"></div>
         <div class="form-group"><label>期望截止时间</label><input id="mDeadline" value="2026-12-31T22:00"></div>
         <div class="form-group"><label>拆解任务项（逗号分隔）</label><input id="mTasks" value="完成部门前置支线,冲刺三角洲巅峰段位"></div>`,
        async () => {
          const tasks = document.getElementById("mTasks").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
          const r = await postAction("submitCustomReq", {
            service_id: sid,
            target_desc: document.getElementById("mTarget").value,
            deadline_at: document.getElementById("mDeadline").value,
            tasks,
          });
          if (r.ok) closeModal(); else showModalErr(r.message);
        }
      );
    };
  });

  document.querySelectorAll("[data-quote]").forEach((b) => {
    b.onclick = () => openModal(
      `整单报价 ${b.dataset.quote}`,
      `<div class="form-group"><label>整单报价（元）</label><input id="mYuan" type="number" value="180" min="1"></div>`,
      async () => {
        const r = await postAction("submitQuote", {
          order_id: b.dataset.quote,
          amount_cent: Math.round(Number(document.getElementById("mYuan").value) * 100),
        });
        if (r.ok) closeModal(); else showModalErr(r.message);
      }
    );
  });

  document.querySelectorAll("[data-quote-ok]").forEach((b) => { b.onclick = () => postAction("confirmQuote", { order_id: b.dataset.quoteOk, accept: true }); });
  document.querySelectorAll("[data-quote-no]").forEach((b) => { b.onclick = () => postAction("confirmQuote", { order_id: b.dataset.quoteNo, accept: false }); });

  document.querySelectorAll("[data-dispatch]").forEach((b) => {
    b.onclick = () => openModal(
      `派单 ${b.dataset.dispatch}`,
      `<div class="form-group"><label>选择接单人员</label><select id="mStaff">${App.state.staffList
        .map((st) => `<option value="${st.profile_id}">${esc(st.display_name)}（${esc(st.bio)}）</option>`)
        .join("")}</select></div>`,
      async () => {
        const r = await postAction("dispatchOrder", {
          order_id: b.dataset.dispatch,
          staff_id: Number(document.getElementById("mStaff").value),
        });
        if (r.ok) closeModal(); else showModalErr(r.message);
      }
    );
  });

  document.querySelectorAll("[data-accept]").forEach((b) => { b.onclick = () => postAction("respondDispatch", { order_id: b.dataset.accept, accept: true }); });
  document.querySelectorAll("[data-reject]").forEach((b) => {
    b.onclick = () => openModal(
      `拒绝指派 ${b.dataset.reject}`,
      `<div class="form-group"><label>拒单说明</label><input id="mReason" value="该时段临时有事"></div>`,
      async () => {
        const r = await postAction("respondDispatch", { order_id: b.dataset.reject, accept: false, reason: document.getElementById("mReason").value });
        if (r.ok) closeModal(); else showModalErr(r.message);
      }
    );
  });

  document.querySelectorAll("[data-cancel]").forEach((b) => {
    b.onclick = () => openModal(
      `取消订单 ${b.dataset.cancel}`,
      `<div class="form-group"><label>取消原因</label><input id="mReason" value="时间调整取消"></div>`,
      async () => {
        const r = await postAction("cancelOrder", { order_id: b.dataset.cancel, reason: document.getElementById("mReason").value });
        if (r.ok) closeModal(); else showModalErr(r.message);
      }
    );
  });

  document.querySelectorAll("[data-progress]").forEach((b) => {
    b.onclick = () => openModal(
      `登记有效服务量 ${b.dataset.progress}`,
      `<div class="form-group"><label>本次有效完成数量</label><input id="mDelta" type="number" value="1" min="1"></div>`,
      async () => {
        const r = await postAction("recordProgress", { order_id: b.dataset.progress, delta_qty: Number(document.getElementById("mDelta").value) });
        if (r.ok) closeModal(); else showModalErr(r.message);
      }
    );
  });

  document.querySelectorAll("[data-task]").forEach((b) => {
    b.onclick = () => {
      const [oid, tid, done] = b.dataset.task.split(":");
      postAction("toggleTask", { order_id: oid, task_id: Number(tid), is_done: Number(done) });
    };
  });

  document.querySelectorAll("[data-add-fee]").forEach((b) => {
    b.onclick = () => openModal(
      `申请陪玩追加 ${b.dataset.addFee}`,
      `<div class="form-group"><label>追加数量（小时/局）</label><input id="mAddQty" type="number" value="1" min="1"></div>`,
      async () => {
        const r = await postAction("applyFeeChange", { order_id: b.dataset.addFee, add_qty: Number(document.getElementById("mAddQty").value) });
        if (r.ok) closeModal(); else showModalErr(r.message);
      }
    );
  });

  document.querySelectorAll("[data-confirm-fc]").forEach((b) => {
    b.onclick = () => postAction("confirmFeeChange", { change_id: Number(b.dataset.confirmFc) });
  });

  document.querySelectorAll("[data-handover]").forEach((b) => {
    b.onclick = () => openModal(
      `代练换人交接 ${b.dataset.handover}`,
      `<div class="form-group"><label>接替人员（可留空退回待派单）</label><select id="mTo"><option value="">退回待派单</option>${App.state.staffList
        .map((st) => `<option value="${st.profile_id}">${esc(st.display_name)}</option>`)
        .join("")}</select></div>
       <div class="form-group"><label>交接说明</label><input id="mNote" value="保留已完成任务项并换人接替"></div>`,
      async () => {
        const toVal = document.getElementById("mTo").value;
        const r = await postAction("handoverBoost", {
          order_id: b.dataset.handover,
          to_staff_id: toVal ? Number(toVal) : null,
          note: document.getElementById("mNote").value,
        });
        if (r.ok) closeModal(); else showModalErr(r.message);
      }
    );
  });

  document.querySelectorAll("[data-submit-res]").forEach((b) => {
    b.onclick = () => postAction("submitResult", { order_id: b.dataset.submitRes, summary: "已完成约定服务，请顾客确认。" });
  });

  document.querySelectorAll("[data-confirm-done]").forEach((b) => {
    b.onclick = () => postAction("confirmComplete", { order_id: b.dataset.confirmDone });
  });

  document.querySelectorAll("[data-raise-obj]").forEach((b) => {
    b.onclick = () => openModal(
      `提出结果异议 ${b.dataset.raiseObj}`,
      `<div class="form-group"><label>差异说明</label><textarea id="mDetail" rows="3" placeholder="请写明实际对局或进度差异"></textarea></div>`,
      async () => {
        const r = await postAction("raiseObjection", { order_id: b.dataset.raiseObj, detail: document.getElementById("mDetail").value });
        if (r.ok) closeModal(); else showModalErr(r.message);
      }
    );
  });

  document.querySelectorAll("[data-resolve-obj]").forEach((b) => {
    b.onclick = () => openModal(
      `店方裁定异议 ${b.dataset.resolveObj}`,
      `<div class="form-group"><label>裁定结论</label><select id="mRework">
         <option value="true">退回补做（回到进行中）</option>
         <option value="false">核实无需补做（直接完成）</option>
       </select></div>
       <div class="form-group"><label>处理理由（必填）</label><textarea id="mReason" rows="3"></textarea></div>`,
      async () => {
        const r = await postAction("resolveObjection", {
          order_id: b.dataset.resolveObj,
          rework: document.getElementById("mRework").value === "true",
          reason: document.getElementById("mReason").value,
        });
        if (r.ok) closeModal(); else showModalErr(r.message);
      }
    );
  });

  document.querySelectorAll("[data-review]").forEach((b) => {
    b.onclick = () => openModal(
      `评价订单 ${b.dataset.review}`,
      `<div class="form-group"><label>评分（1-5）</label><input id="mScore" type="number" min="1" max="5" value="5"></div>
       <div class="form-group"><label>评价内容</label><textarea id="mContent" rows="3">配合默契，响应及时</textarea></div>`,
      async () => {
        const r = await postAction("submitReview", {
          order_id: b.dataset.review,
          score: Number(document.getElementById("mScore").value),
          content: document.getElementById("mContent").value,
        });
        if (r.ok) closeModal(); else showModalErr(r.message);
      }
    );
  });

  const btnNew = document.getElementById("btnNewService");
  if (btnNew) btnNew.onclick = () => openServiceEditor(null);
  document.querySelectorAll("[data-edit-svc]").forEach((b) => {
    b.onclick = () => {
      const svc = App.state.services.find((x) => x.service_id === Number(b.dataset.editSvc));
      openServiceEditor(svc);
    };
  });
}

function openServiceEditor(svc) {
  openModal(
    svc ? "编辑服务项目" : "新增服务项目",
    `<div class="form-group"><label>游戏名称</label><input id="sGame" value="${esc(svc?.game_name || "三角洲行动")}"></div>
     <div class="form-group"><label>服务名称</label><input id="sName" value="${esc(svc?.service_name || "")}"></div>
     <div class="form-group"><label>服务类型</label><select id="sType">
       <option ${svc?.service_type === "按时陪玩" ? "selected" : ""}>按时陪玩</option>
       <option ${svc?.service_type === "按局陪玩" ? "selected" : ""}>按局陪玩</option>
       <option ${svc?.service_type === "目标代练" ? "selected" : ""}>目标代练</option>
     </select></div>
     <div class="form-group"><label>计费单位</label><select id="sUnit">
       <option ${svc?.billing_unit === "小时" ? "selected" : ""}>小时</option>
       <option ${svc?.billing_unit === "局" ? "selected" : ""}>局</option>
       <option ${svc?.billing_unit === "整单" ? "selected" : ""}>整单</option>
     </select></div>
     <div class="form-group"><label>单价（元）</label><input id="sYuan" type="number" value="${svc ? svc.unit_price_cent / 100 : 39}"></div>
     <div class="form-group"><label>在售状态</label><select id="sSale">
       <option value="1" ${svc?.is_on_sale !== 0 ? "selected" : ""}>在售</option>
       <option value="0" ${svc?.is_on_sale === 0 ? "selected" : ""}>下架</option>
     </select></div>`,
    async () => {
      const r = await postAction("saveService", {
        service_id: svc?.service_id || null,
        game_name: document.getElementById("sGame").value,
        service_name: document.getElementById("sName").value,
        service_type: document.getElementById("sType").value,
        billing_unit: document.getElementById("sUnit").value,
        unit_price_cent: Math.round(Number(document.getElementById("sYuan").value) * 100),
        is_on_sale: Number(document.getElementById("sSale").value),
      });
      if (r.ok) closeModal(); else showModalErr(r.message);
    }
  );
}

document.getElementById("btnLogout").onclick = () => postAction("logout");
document.getElementById("modalCancel").onclick = closeModal;
document.getElementById("modalSubmit").onclick = () => { if (App.modalHandler) App.modalHandler(); };

document.getElementById("btnLoginModal").onclick = () => {
  openModal(
    "账号登录或顾客注册",
    `<div class="form-group"><label>操作模式</label><select id="authMode"><option value="login">登录</option><option value="register">注册新顾客</option></select></div>
     <div class="form-group"><label>账号</label><input id="authAcc" placeholder="请输入账号"></div>
     <div class="form-group"><label>显示名称（注册时填写）</label><input id="authName" placeholder="请输入昵称"></div>
     <div class="form-group"><label>密码</label><input id="authPwd" type="password" placeholder="请输入密码"></div>`,
    async () => {
      const mode = document.getElementById("authMode").value;
      const r = await postAction(mode, {
        account: document.getElementById("authAcc").value,
        display_name: document.getElementById("authName").value,
        password: document.getElementById("authPwd").value,
      });
      if (r.ok) closeModal(); else showModalErr(r.message);
    }
  );
};

fetchState();
