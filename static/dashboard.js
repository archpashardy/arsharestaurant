"use strict";

document.addEventListener("DOMContentLoaded", () => {
  // 1. Dismiss flash notifications
  document.querySelectorAll(".notice-close").forEach((button) => {
    button.addEventListener("click", () => {
      const notice = button.closest(".notice");
      if (notice) {
        notice.remove();
      }
    });
  });

  // 2. Password visibility toggle
  document.querySelectorAll("[data-toggle-password]").forEach((button) => {
    button.addEventListener("click", () => {
      const targetId = button.dataset.togglePassword;
      const input = document.getElementById(targetId);
      if (!input) return;

      const isPassword = input.type === "password";
      input.type = isPassword ? "text" : "password";
      button.setAttribute(
        "aria-label",
        isPassword ? "Sembunyikan password" : "Tampilkan password"
      );
    });
  });

  // 3. New reservation ordering mode & live total
  const orderingMode = document.getElementById("ordering-mode");
  const preorderMenu = document.getElementById("preorder-menu");
  const liveTotalEl = document.getElementById("preorder-live-total");

  function formatRupiah(amount) {
    return "Rp " + Number(amount || 0).toLocaleString("en-US");
  }

  function updatePreorderTotal() {
    if (!preorderMenu || !liveTotalEl) return;

    let total = 0;
    preorderMenu
      .querySelectorAll('input[name^="quantity_"]')
      .forEach((input) => {
        const qty = Math.max(0, Math.min(20, Number(input.value) || 0));
        const price = Number(input.dataset.price) || 0;
        total += qty * price;
      });

    liveTotalEl.textContent = formatRupiah(total);
  }

  function updateOrderingMode() {
    if (!orderingMode || !preorderMenu) return;

    const isPreorder = orderingMode.value === "PREORDER";
    preorderMenu.hidden = !isPreorder;

    preorderMenu
      .querySelectorAll('input[name^="quantity_"], select[name^="option_"]')
      .forEach((field) => {
        field.disabled = !isPreorder;
      });

    preorderMenu.querySelectorAll("[data-qty-step]").forEach((btn) => {
      btn.disabled = !isPreorder;
    });

    updatePreorderTotal();
  }

  if (orderingMode) {
    orderingMode.addEventListener("change", updateOrderingMode);
    updateOrderingMode();
  }

  if (preorderMenu) {
    preorderMenu
      .querySelectorAll('input[name^="quantity_"]')
      .forEach((input) => {
        input.addEventListener("input", updatePreorderTotal);
      });

    preorderMenu.querySelectorAll("[data-qty-step]").forEach((button) => {
      button.addEventListener("click", () => {
        const control = button.closest(".qty-control");
        const input = control?.querySelector('input[type="number"]');
        if (!input || input.disabled) return;

        const step = Number(button.dataset.qtyStep) || 0;
        const min = Number(input.min || 0);
        const max = Number(input.max || 20);
        const current = Number(input.value) || 0;
        const next = Math.max(min, Math.min(max, current + step));

        input.value = String(next);
        updatePreorderTotal();
      });
    });
  }

  // 4. Edit reservation ordering mode (inside modal)
  document.querySelectorAll(".edit-ordering-mode").forEach((select) => {
    const form = select.closest("form");
    const menu = form?.querySelector(".edit-preorder-menu");
    if (!menu) return;

    function updateEditMenu() {
      const isPreorder = select.value === "PREORDER";
      menu.hidden = !isPreorder;

      menu
        .querySelectorAll('input[name^="quantity_"], select[name^="option_"]')
        .forEach((field) => {
          field.disabled = !isPreorder;
        });
    }

    select.addEventListener("change", updateEditMenu);
    updateEditMenu();
  });

  // 5. Modal dialogs (open / close / backdrop click)
  document.querySelectorAll("[data-open-modal]").forEach((trigger) => {
    trigger.addEventListener("click", () => {
      const modalId = trigger.dataset.openModal;
      const dialog = document.getElementById(modalId);
      if (dialog && typeof dialog.showModal === "function") {
        dialog.showModal();
      }
    });
  });

  document.querySelectorAll("dialog.modal-dialog").forEach((dialog) => {
    dialog.querySelectorAll("[data-close-modal]").forEach((closeBtn) => {
      closeBtn.addEventListener("click", () => {
        dialog.close();
      });
    });

    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) {
        dialog.close();
      }
    });
  });

  // 6. Reservations status filter + search
  const reservationsTable = document.getElementById("reservations-table");
  const filterTabs = document.querySelectorAll("[data-status-filter]");
  const searchInput = document.getElementById("reservation-search");
  const countBadge = document.getElementById("reservation-count-badge");

  if (reservationsTable) {
    let activeStatus = "ALL";
    const rows = Array.from(
      reservationsTable.querySelectorAll("tbody tr[data-status]")
    );

    function applyReservationFilters() {
      const query = (searchInput?.value || "").trim().toLowerCase();
      let visibleCount = 0;

      rows.forEach((row) => {
        const rowStatus = row.dataset.status || "";
        const rowSearch = row.dataset.search || "";
        const matchesStatus =
          activeStatus === "ALL" || rowStatus === activeStatus;
        const matchesQuery = !query || rowSearch.includes(query);

        const visible = matchesStatus && matchesQuery;
        row.hidden = !visible;
        if (visible) visibleCount += 1;
      });

      if (countBadge) {
        countBadge.textContent = `${visibleCount} records`;
      }
    }

    filterTabs.forEach((tab) => {
      tab.addEventListener("click", () => {
        activeStatus = tab.dataset.statusFilter || "ALL";
        filterTabs.forEach((t) => t.classList.remove("active"));
        tab.classList.add("active");
        applyReservationFilters();
      });
    });

    if (searchInput) {
      searchInput.addEventListener("input", applyReservationFilters);
    }
  }

  // 7. Confirmation dialogs
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const message = form.dataset.confirm || "Continue?";
      if (!window.confirm(message)) {
        event.preventDefault();
      }
    });
  });
});
