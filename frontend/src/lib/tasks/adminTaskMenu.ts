const OPEN_TASK_MENU = "[data-admin-tasks-surface] details.efhc-admin-task-more[open]";

export function closeAdminTaskMenu(target: Element): void {
  target.closest("details.efhc-admin-task-more")?.removeAttribute("open");
}

// Capture before React or native controls: the first outside tap dismisses
// the menu, without also opening an editor, navigating or submitting an action.
export function bindAdminTaskMenuDismissal(doc: Document): () => void {
  let consumeClick = false;
  function openMenus() {
    return Array.from(doc.querySelectorAll<HTMLDetailsElement>(OPEN_TASK_MENU));
  }
  function outside(event: Event): HTMLDetailsElement[] {
    const menus = openMenus();
    const target = event.target;
    return target instanceof Node && menus.some(menu => menu.contains(target)) ? [] : menus;
  }
  function consume(event: Event): void {
    event.preventDefault();
    event.stopImmediatePropagation();
  }
  function pointerDown(event: PointerEvent): void {
    consumeClick = false;
    const menus = outside(event);
    if (!menus.length) return;
    consumeClick = true;
    for (const menu of menus) menu.open = false;
    consume(event);
  }
  function click(event: MouseEvent): void {
    if (consumeClick) {
      consumeClick = false;
      consume(event);
      return;
    }
    const menus = outside(event);
    if (!menus.length) return;
    for (const menu of menus) menu.open = false;
    consume(event);
  }
  function pointerCancel(): void {
    consumeClick = false;
  }
  function keyDown(event: KeyboardEvent): void {
    consumeClick = false;
    if (event.key !== "Escape") return;
    const menus = openMenus();
    if (!menus.length) return;
    for (const menu of menus) menu.open = false;
    consume(event);
  }
  doc.addEventListener("pointerdown", pointerDown, true);
  doc.addEventListener("click", click, true);
  doc.addEventListener("pointercancel", pointerCancel, true);
  doc.addEventListener("keydown", keyDown, true);
  return () => {
    doc.removeEventListener("pointerdown", pointerDown, true);
    doc.removeEventListener("click", click, true);
    doc.removeEventListener("pointercancel", pointerCancel, true);
    doc.removeEventListener("keydown", keyDown, true);
  };
}
