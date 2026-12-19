function choose(buttons, selected, show) {
  for (const button of buttons) {
    button.setAttribute("aria-pressed", String(button === selected))
    show(button, button === selected)
  }
}

const formats = document.querySelectorAll("[data-format]")
for (const button of formats) {
  button.addEventListener("click", () => {
    choose(formats, button, (item, active) => {
      document.querySelector(`.paper img[src="${item.dataset.format}.png"]`).hidden = !active
    })
  })
}

const topics = document.querySelectorAll("[data-recipe]")
function selectRecipe(button) {
  choose(topics, button, (item, active) => {
    document.getElementById(item.dataset.recipe).hidden = !active
  })
}
for (const button of topics) {
  button.addEventListener("click", () => selectRecipe(button))
}
selectRecipe(topics[0])
document.documentElement.classList.add("interactive")

for (const box of document.querySelectorAll(".snippet, pre")) {
  const button = document.createElement("button")
  const code = box.querySelector("code")
  button.className = "copy"
  button.setAttribute("aria-label", "Copy code")
  button.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" aria-hidden="true"><rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 5V4a1 1 0 0 0-1-1H4a1 1 0 0 0-1 1v11a1 1 0 0 0 1 1h1"/></svg>'
  let reset
  button.addEventListener("click", async () => {
    const status = document.querySelector('[role="status"]')
    try {
      await navigator.clipboard.writeText(code.textContent)
      status.textContent = "Copied to clipboard"
      button.classList.add("copied")
      clearTimeout(reset)
      reset = setTimeout(() => {
        button.classList.remove("copied")
        status.textContent = ""
      }, 1800)
    } catch {
      window.getSelection().selectAllChildren(code)
      status.textContent = "Code selected. Use your keyboard to copy."
    }
  })
  box.append(button)
}
