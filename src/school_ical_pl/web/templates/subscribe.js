
const statusLine = document.getElementById("copy-status");
for (const button of document.querySelectorAll("button[data-copy]")) {
  const field = document.getElementById(button.dataset.copy);
  button.hidden = false;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(field.value);
      statusLine.textContent = statusLine.dataset.copied;
    } catch {
      field.select();
      statusLine.textContent = statusLine.dataset.failed;
    }
  });
}
