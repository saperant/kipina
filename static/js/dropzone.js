// Drop a file on a [data-dropzone] label: it goes into the label's file input.
// Without this script the file input still works by choosing the file.
(function () {
  "use strict";
  for (const zone of document.querySelectorAll("[data-dropzone]")) {
    const input = zone.querySelector("input[type=file]");
    if (!input) continue;
    const name = document.createElement("strong");
    name.className = "dropzone-file";
    zone.appendChild(name);
    const show = () => {
      name.textContent = input.files.length ? input.files[0].name : "";
    };
    input.addEventListener("change", show);
    for (const type of ["dragenter", "dragover"]) {
      zone.addEventListener(type, (event) => {
        event.preventDefault();
        zone.classList.add("dragging");
      });
    }
    for (const type of ["dragleave", "dragend"]) {
      zone.addEventListener(type, () => zone.classList.remove("dragging"));
    }
    zone.addEventListener("drop", (event) => {
      event.preventDefault();
      zone.classList.remove("dragging");
      if (event.dataTransfer.files.length) {
        input.files = event.dataTransfer.files;
        show();
      }
    });
  }
})();
