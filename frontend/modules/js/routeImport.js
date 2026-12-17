/* ==========================================================================
   BUSTRACK
   ROUTE IMPORT MODULE
   ==========================================================================
   Handles:
   • Excel Preview
   • Excel Import
   • Route Preview
   • Success Dialog
   • Automatic Refresh
========================================================================== */
import { Modal } from "/static/common/modal.js";
import { escapeHtml } from "/static/common/security.js";

/* ==========================================================================
   API
========================================================================== */

const API = {

    PREVIEW : "/api/routes/preview",

    IMPORT : "/api/routes/import",

    BACKUP_EXPORT : "/api/routes/backup/export",

    BACKUP_PREVIEW : "/api/routes/backup/preview",

    BACKUP_RESTORE : "/api/routes/backup/restore"

};

export async function downloadRouteBackup(){

    try{

        const response = await fetch(API.BACKUP_EXPORT);

        if(!response.ok){

            const error = await response.json().catch(() => ({}));

            throw new Error(error.detail || "Unable to export the route backup.");

        }

        const blob = await response.blob();

        const disposition = response.headers.get("Content-Disposition") || "";

        const filename = disposition.match(/filename="?([^";]+)"?/i)?.[1] || "BusTrack-routes.xlsx";

        const url = URL.createObjectURL(blob);

        const link = document.createElement("a");

        link.href = url;

        link.download = filename;

        document.body.appendChild(link);

        link.click();

        link.remove();

        URL.revokeObjectURL(url);

        Modal.success({

            title:"Route Backup Exported",

            subtitle:"All routes, ordered stops, assignments, geofences, schedules, and saved map paths are in the downloaded workbook."

        });

    }

    catch(error){

        Modal.error({ title:"Export Failed", subtitle:error.message });

    }

}

export function showRouteBackupRestoreModal(onSuccess = null){

    let selectedFile = null;

    let previewLoaded = false;

    Modal.form({

        eyebrow:"ROUTE BACKUP",

        title:"Restore Routes",

        subtitle:"Restore a complete BusTrack route backup. Existing matching route and stop codes will be updated safely.",

        size:"lg",

        submitText:"Restore Backup",

        content:`

            <div class="route-import-wrapper route-backup-restore">

                <section class="import-upload-card">

                    <div class="upload-icon">↺</div>

                    <div class="upload-content">

                        <h3>BusTrack Route Backup</h3>

                        <p>Select the .xlsx file previously exported from this Routes module.</p>

                        <input id="route-backup-file" type="file" accept=".xlsx" hidden>

                        <button id="choose-backup-btn" class="primary-btn" type="button">Choose Backup File</button>

                        <div id="selected-backup-file" class="selected-file">No file selected</div>

                    </div>

                </section>

                <section id="backup-preview-area" class="preview-area">

                    <div class="preview-placeholder">Select a BusTrack route backup to verify it before restoring.</div>

                </section>

            </div>`,

        onOpen(){

            const modal = document.querySelector(".modal");

            const input = modal?.querySelector("#route-backup-file");

            modal?.querySelector("#choose-backup-btn")?.addEventListener("click", () => input?.click());

            input?.addEventListener("change", async event => {

                selectedFile = event.target.files?.[0] || null;

                previewLoaded = false;

                if(!selectedFile) return;

                modal.querySelector("#selected-backup-file").textContent = selectedFile.name;

                const preview = modal.querySelector("#backup-preview-area");

                preview.innerHTML = `<div class="preview-loading">Verifying complete route backup…</div>`;

                const body = new FormData();

                body.append("file", selectedFile);

                try{

                    const response = await fetch(API.BACKUP_PREVIEW, { method:"POST", body });

                    const result = await response.json();

                    if(!response.ok) throw new Error(result.detail || "Backup verification failed.");

                    previewLoaded = true;

                    preview.innerHTML = `

                        <div class="preview-summary route-backup-summary">

                            <div class="summary-card"><span>Routes</span><h2>${escapeHtml(result.routes)}</h2></div>

                            <div class="summary-card"><span>Ordered Stops</span><h2>${escapeHtml(result.route_stops)}</h2></div>

                            <div class="summary-card"><span>Saved Paths</span><h2>${escapeHtml(result.traced_routes)}</h2></div>

                            <div class="summary-card"><span>Map Points</span><h2>${escapeHtml(result.geometry_points)}</h2></div>

                        </div>

                        <div class="preview-ready"><strong>Backup verified.</strong><span>Route codes, stop codes, assignments, schedules, geofences, ordered stops, and map paths are ready to restore.</span></div>`;

                }

                catch(error){

                    preview.innerHTML = `<div class="preview-error">${escapeHtml(error.message)}</div>`;

                }

            });

        },

        async onSubmit(){

            if(!selectedFile || !previewLoaded){

                Modal.warning({ title:"Verified Backup Required", subtitle:"Choose and verify a BusTrack route backup before restoring." });

                return false;

            }

            const body = new FormData();

            body.append("file", selectedFile);

            try{

                const response = await fetch(API.BACKUP_RESTORE, { method:"POST", body });

                const result = await response.json();

                if(!response.ok) throw new Error(result.detail || "Unable to restore the route backup.");

                const warnings = [

                    ...(result.unmatched_buses || []).map(value => `Bus ${value} was not found`),

                    ...(result.unmatched_drivers || []).map(value => `Driver ${value} was not found`),

                ];

                Modal.success({

                    title:"Routes Restored",

                    subtitle:warnings.length ? `Route data was restored. ${warnings.join("; ")}.` : "Every route and its complete saved details were restored successfully.",

                    content:`<div class="import-summary"><div class="summary-card"><span>Routes Created</span><h2>${escapeHtml(result.routes_created)}</h2></div><div class="summary-card"><span>Routes Updated</span><h2>${escapeHtml(result.routes_updated)}</h2></div><div class="summary-card"><span>Stops Restored</span><h2>${escapeHtml(result.route_stops_restored)}</h2></div><div class="summary-card"><span>Paths Restored</span><h2>${escapeHtml(result.traces_restored)}</h2></div></div>`

                });

                if(typeof onSuccess === "function") await onSuccess();

                return true;

            }

            catch(error){

                Modal.error({ title:"Restore Failed", subtitle:error.message });

                return false;

            }

        }

    });

}

/* ==========================================================================
   MODULE STATE
========================================================================== */

const state = {

    selectedFile : null,

    previewData : null,

    previewLoaded : false,

    onSuccess : null

};

/* ==========================================================================
   PUBLIC
========================================================================== */

export function showRouteImportModal(onSuccess = null){

    state.selectedFile = null;

    state.previewData = null;

    state.previewLoaded = false;

    state.onSuccess = onSuccess;

    Modal.form({

        eyebrow : "TRANSPORT MANAGEMENT",

        title : "Import Routes",

        subtitle :
            "Import transport routes directly from the official Excel sheet.",

        size : "lg",

        submitText : "Import",

        content : renderBody(),

        onOpen(){

            bindEvents();

        },

        onSubmit : importExcel

    });

}

/* ==========================================================================
   BODY
========================================================================== */

function renderBody(){

    return `

        <div class="route-import-wrapper">

            <section class="import-upload-card">

                <div class="upload-icon">

                    📄

                </div>

                <div class="upload-content">

                    <h3>

                        Transport Excel

                    </h3>

                    <p>

                        Select the official transport department Excel file.

                    </p>

                    <input

                        id="route-import-file"

                        type="file"

                        accept=".xlsx,.xls"

                        hidden

                    >

                    <button

                        id="choose-file-btn"

                        class="primary-btn"

                        type="button"

                    >

                        Choose Excel File

                    </button>

                    <div

                        id="selected-file"

                        class="selected-file"

                    >

                        No file selected

                    </div>

                </div>

            </section>

            <section

                id="preview-area"

                class="preview-area"

            >

                <div class="preview-placeholder">

                    Select an Excel file to preview.

                </div>

            </section>

        </div>

    `;

}
/* ==========================================================================
   EVENTS
========================================================================== */

function bindEvents(){

    const modal = document.querySelector(".modal");

    const fileInput = modal.querySelector("#route-import-file");


    const chooseButton = modal.querySelector("#choose-file-btn");


    if(!chooseButton){

        console.error("Button not found");

        return;

    }

    if(!fileInput){

        console.error("Input not found");

        return;

    }

    chooseButton.onclick = () => {

        fileInput.click();

    };

    fileInput.onchange = previewExcel;

}
/* ==========================================================================
   PREVIEW EXCEL
========================================================================== */

async function previewExcel(event){

    const file = event.target.files[0];

    if(!file){

        return;

    }

    state.selectedFile = file;

    state.previewLoaded = false;

    document.querySelector(

        "#selected-file"

    ).textContent = file.name;

    const preview = document.querySelector(

        "#preview-area"

    );

    preview.innerHTML = `

        <div class="preview-loading">

            Reading Excel...

        </div>

    `;

    const formData = new FormData();

    formData.append(

        "file",

        file

    );

    try{

        const response = await fetch(

            API.PREVIEW,

            {

                method:"POST",

                body:formData

            }

        );

        const result = await response.json();

        if(!response.ok){

            throw new Error(

                result.detail ||

                "Preview failed."

            );

        }

        state.previewData = result;

        state.previewLoaded = true;

        renderPreview(result);

    }

    catch(error){

        console.error(error);

        preview.innerHTML = `

            <div class="preview-error">

                ${escapeHtml(error.message)}

            </div>

        `;

    }

}

/* ==========================================================================
   RENDER PREVIEW
========================================================================== */

function renderPreview(result){

    const preview = document.querySelector(

        "#preview-area"

    );

    if(

        !result.routes ||

        !result.routes.length

    ){

        preview.innerHTML = `

            <div class="preview-empty">

                No routes found.

            </div>

        `;

        return;

    }

    preview.innerHTML = `

        <div class="preview-summary">

            <div class="summary-card">

                <span>

                    Routes

                </span>

                <h2>

                    ${result.routes.length}

                </h2>

            </div>

            <div class="summary-card">

                <span>

                    Stops

                </span>

                <h2>

                    ${result.routes.reduce(

                        (total, route) =>

                            total + Number(route.total_stops || 0),

                        0

                    )}

                </h2>

            </div>

        </div>

        <div class="preview-grid">

            ${result.routes.map(

                renderRouteCard

            ).join("")}

        </div>

    `;

}

/* ==========================================================================
   ROUTE CARD
========================================================================== */

function renderRouteCard(route){

    return `

        <article class="preview-card">

            <div class="preview-card-header">

                <div class="preview-route-icon">

                    🚌

                </div>

                <div>

                    <h3>

                        ${escapeHtml(route.route_name)}

                    </h3>

                    <p>

                        Ready to Import

                    </p>

                </div>

            </div>

            <div class="preview-details">

                <div>

                    <span>

                        Bus

                    </span>

                    <strong>

                        ${escapeHtml(route.bus_number || "Not Assigned")}

                    </strong>

                </div>

                <div>

                    <span>

                        Driver

                    </span>

                    <strong>

                        ${escapeHtml(route.driver_name || "Not Assigned")}

                    </strong>

                </div>

                <div>

                    <span>

                        Stops

                    </span>

                    <strong>

                        ${escapeHtml(route.total_stops)}

                    </strong>

                </div>

            </div>

        </article>

    `;

}
/* ==========================================================================
   IMPORT EXCEL
========================================================================== */

async function importExcel(){

    if(!state.previewLoaded){

        Modal.warning({

            title:"Preview Required",

            subtitle:"Please preview the Excel before importing."

        });

        return false;

    }

    try{

        const formData = new FormData();

        formData.append(

            "file",

            state.selectedFile

        );

        const response = await fetch(

            API.IMPORT,

            {

                method:"POST",

                body:formData

            }

        );

        const result = await response.json();

        if(!response.ok){

            throw new Error(

                result.detail ||

                "Unable to import Excel."

            );

        }

        const unmatchedBuses = Array.isArray(result.unmatched_buses)
            ? result.unmatched_buses
            : [];

        Modal.success({

            title:"Import Successful",

            subtitle: unmatchedBuses.length
                ? `Routes imported. Bus assignment was skipped for: ${unmatchedBuses.join(", ")}.`
                : "Routes have been imported successfully.",

            content:`

                <div class="import-summary">

                    <div class="summary-card">

                        <span>

                            Routes Created

                        </span>

                        <h2>

                            ${result.routes_created}

                        </h2>

                    </div>

                    <div class="summary-card">

                        <span>

                            Stops Created

                        </span>

                        <h2>

                            ${result.stops_created}

                        </h2>

                    </div>

                </div>

            `

        });

        if(typeof state.onSuccess==="function"){

            await state.onSuccess();

        }

        return true;

    }

    catch(error){

        console.error(error);

        Modal.error({

            title:"Import Failed",

            subtitle:error.message

        });

        return false;

    }

}
