/* Explicit local Zigbee2MQTT setup and device allowlist. */
export function installSmartHome(host) {
  if (!host || window.SAKURA_EDITION === "vtuber") return;
  const card = document.createElement("details");
  card.className = "studio-card";
  card.dataset.smartHome = "";
  card.innerHTML = `<summary><strong>Home lights &amp; switches</strong></summary>
        <p>Connect your own local Zigbee2MQTT broker, then allow individual devices.</p>
        <label><input data-enabled type="checkbox"> Enable my home-device connection</label>
        <label>Broker IP<input data-host value="127.0.0.1" maxlength="64"></label>
        <label>Port<select data-port><option>1883</option><option>8883</option></select></label>
        <label><input data-tls type="checkbox"> Use verified TLS</label>
        <label>Username<input data-username maxlength="128" autocomplete="off"></label>
        <label>Password<input data-password type="password" maxlength="500" autocomplete="new-password" placeholder="Leave blank to keep saved password"></label>
        <label>Base topic<input data-topic value="zigbee2mqtt" maxlength="64"></label>
        <button data-save type="button">Save and connect</button>
        <button data-disconnect type="button">Disconnect</button>
        <button data-refresh type="button">Refresh devices</button>
        <p data-status role="status"></p><div data-devices></div>`;
  host.append(card);
  const field = (name) => card.querySelector("[data-" + name + "]");
  let snapshot = null;
  let busy = false;
  for (const element of card.querySelectorAll(
    "input:not([type=checkbox]),select",
  )) {
    element.style.cssText =
      "display:block;width:100%;box-sizing:border-box;margin:6px 0 12px";
  }
  async function request(path = "", body) {
    const response = await fetch(
      "/api/companion/studio/home" + path,
      body === undefined
        ? {}
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          },
    );
    const data = await response.json();
    if (!response.ok)
      throw Error(data.detail || "Home-device connection unavailable.");
    return data;
  }
  async function work(action) {
    if (busy) return;
    busy = true;
    try {
      await action();
    } catch (error) {
      field("status").textContent = error.message;
    } finally {
      busy = false;
    }
  }
  function display(data) {
    snapshot = data;
    const config = data.config;
    for (const key of ["enabled", "tls"]) field(key).checked = config[key];
    for (const key of ["host", "port", "username"])
      field(key).value = config[key];
    field("topic").value = config.base_topic;
    field("password").value = "";
    field("status").textContent =
      data.error ||
      (data.connected
        ? "Connected to your broker."
        : config.enabled
          ? "Connecting. Refresh to check the broker response."
          : "Home-device connection is off.");
    field("devices").replaceChildren();
    for (const device of data.devices) {
      const row = document.createElement("div");
      row.style.cssText = "margin:12px 0;overflow-wrap:anywhere";
      const label = document.createElement("label");
      const allowed = document.createElement("input");
      allowed.type = "checkbox";
      allowed.checked = device.allowed;
      allowed.dataset.deviceId = device.id;
      label.append(
        allowed,
        document.createTextNode(" Allow " + device.name + " · " + device.state),
      );
      row.append(label);
      for (const state of ["ON", "OFF"]) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = state === "ON" ? "Turn on" : "Turn off";
        button.disabled = !device.allowed || !data.connected;
        button.onclick = () =>
          work(async () => {
            const review = await request("/review", { id: device.id, state });
            if (
              !window.confirm(
                "Send " + review.state + " to " + review.device + "?",
              )
            )
              return;
            const result = await request("/run", {
              review_id: review.review_id,
            });
            field("status").textContent =
              result.message +
              " Last reported state " +
              result.confirmed_state +
              ".";
          });
        row.append(button);
      }
      field("devices").append(row);
    }
  }
  async function refresh() {
    display(await request());
  }
  field("refresh").onclick = () => work(refresh);
  field("disconnect").onclick = () =>
    work(async () =>
      display(await request("", { config: { enabled: false } })),
    );
  field("save").onclick = () =>
    work(async () => {
      if (!snapshot) await refresh();
      const payload = {
        config: {
          enabled: field("enabled").checked,
          host: field("host").value,
          port: Number(field("port").value),
          tls: field("tls").checked,
          username: field("username").value,
          base_topic: field("topic").value,
          allowed: [...card.querySelectorAll("[data-device-id]:checked")].map(
            (element) => element.dataset.deviceId,
          ),
        },
      };
      if (field("password").value) payload.password = field("password").value;
      display(await request("", payload));
    });
  void refresh().catch((error) => {
    field("status").textContent = error.message;
  });
}
