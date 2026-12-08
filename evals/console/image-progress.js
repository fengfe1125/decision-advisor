(() => {
  const labels = {
    preparing: "整理人物资料与提示词",
    auth: "准备 ChatGPT 授权",
    images: "等待 Images API 生成图片",
    responses: "等待 ChatGPT 生成图片",
    svg: "等待模型绘制 SVG 海报",
    fallback: "切换生成方式",
    template: "生成本地模板海报",
    saving: "保存图片",
    done: "图片已生成",
    failed: "图片生成失败，可以重试",
    interrupted: "生成已中断，可以重试",
  };

  function eventTitle(event) {
    return event.stage === "done" && event.method === "deterministic_svg_fallback"
      ? "本地模板海报已生成" : labels[event.stage];
  }

  function eventRow(event) {
    const li = document.createElement("li");
    const title = document.createElement("span");
    title.textContent = eventTitle(event);
    if (event.model) title.textContent += ` · ${event.model}`;
    li.append(title);
    if (event.detail) {
      const note = document.createElement("div");
      note.className = "ig-note";
      note.textContent = event.detail;
      li.append(note);
    }
    const text = event.prompt || event.revised_prompt;
    if (text) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = event.prompt ? "查看发送给模型的提示词" : "查看模型改写后的提示词";
      details.append(summary);
      const prompts = event.system_prompt
        ? [["系统提示词", event.system_prompt], ["用户提示词", text]]
        : [["", text]];
      for (const [label, value] of prompts) {
        if (label) {
          const heading = document.createElement("b");
          heading.textContent = label;
          details.append(heading);
        }
        const pre = document.createElement("pre");
        pre.textContent = value;
        details.append(pre);
      }
      li.append(details);
    }
    return li;
  }

  window.mountImageProgress = function ({ panel, button, url, api, params, hasImage, onImage, onError, AuthError }) {
    const heading = panel.querySelector("[role=status]");
    const timeline = panel.querySelector("ol");
    const elapsed = panel.querySelector(".ig-elapsed");
    const notice = panel.querySelector(".ig-notice");
    let job = null;

    function controls(busy) {
      button.disabled = busy;
      button.textContent = busy ? "正在生成…" : (hasImage() ? "重新生成图片" : "调用 GPT 生成图片");
    }

    function render(state) {
      const events = state.events || [];
      const last = events.at(-1);
      const busy = state.status === "running";
      controls(busy);
      panel.hidden = !last;
      if (!last) return;
      panel.dataset.status = state.status;
      const title = state.status === "interrupted" ? labels.interrupted : eventTitle(last);
      if (heading.textContent !== title) heading.textContent = title;
      if (job?.id !== state.id) timeline.replaceChildren();
      for (const event of events.slice(timeline.children.length)) timeline.append(eventRow(event));
      elapsed.textContent = `已用时 ${state.elapsed_seconds} 秒`;
    }

    async function poll() {
      if (!panel.isConnected) return;
      try {
        const state = await api(`${url}/progress`);
        if (!panel.isConnected) return;
        notice.hidden = true;
        render(state);
        const initial = !job;
        const newResult = state.status === "done" && (job?.id !== state.id || job.status === "running");
        job = state;
        if (state.status === "running") setTimeout(poll, 1000);
        if (initial || newResult) {
          try { await onImage(newResult); } catch (err) { if (panel.isConnected) onError(err); }
          if (panel.isConnected && job === state) controls(state.status === "running");
        }
      } catch (err) {
        if (!panel.isConnected) return;
        if (err instanceof AuthError) { onError(err); return; }
        panel.hidden = false;
        notice.hidden = false;
        notice.textContent = "进度连接暂时中断，正在重连…";
        setTimeout(poll, 2500);
      }
    }

    button.onclick = async () => {
      const request = params();
      controls(true);
      panel.hidden = false;
      panel.dataset.status = "running";
      heading.textContent = "正在提交图片生成任务";
      elapsed.textContent = "";
      try {
        const state = await api(`${url}?background=true`, { method: "POST", body: JSON.stringify(request) });
        if (!panel.isConnected) return;
        render(state);
        job = state;
      } catch (err) {
        if (panel.isConnected) onError(err);
      }
      if (panel.isConnected) poll();
    };

    controls(true);
    poll();
  };
})();
