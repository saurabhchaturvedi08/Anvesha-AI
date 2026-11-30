// The desktop app's start page: asks for the Anvesha server's address, then hands it to
// the app (src-tauri/src/main.rs), which saves it and opens the server in this window.

const DEFAULT_ADDRESS = "http://localhost:3000";

function invoke(command, args) {
  return window.__TAURI__.core.invoke(command, args);
}

async function main() {
  const form = document.getElementById("connect");
  const input = document.getElementById("address");
  const error = document.getElementById("error");
  const button = form.querySelector("button");

  const saved = await invoke("get_server").catch(() => null);
  input.value = saved || DEFAULT_ADDRESS;
  input.focus();
  input.select();

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.hidden = true;
    button.disabled = true;
    button.textContent = "Connecting…";
    try {
      await invoke("connect", { address: input.value });
    } catch (problem) {
      error.textContent = String(problem);
      error.hidden = false;
      button.disabled = false;
      button.textContent = "Connect";
    }
  });
}

document.addEventListener("DOMContentLoaded", () => void main());
