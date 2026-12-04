// Makerspace frontend: uses existing Flask endpoints only.
// Set this to the backend URL if the group changes its host or port.
const API_BASE = "http://127.0.0.1:5001/api";
const $ = id => document.getElementById(id);

async function apiRequest(endpoint, options = {}) {
    let response;
    try {
        response = await fetch(`${API_BASE}${endpoint}`, { cache: "no-store", ...options });
    } catch {
        throw new Error("Cannot connect to Flask. Check that the backend is running and FRONTEND_ORIGIN matches this page.");
    }
    const data = await response.json().catch(() => null);
    if (!response.ok) {
        throw new Error(data?.error?.message || `Request failed (${response.status}).`);
    }
    if (data === null) throw new Error("The backend did not return valid JSON.");
    return data;
}

async function getList(endpoint, params = new URLSearchParams()) {
    const query = params.toString();
    const data = await apiRequest(endpoint + (query ? `?${query}` : ""));
    if (!Array.isArray(data)) throw new Error("Unexpected response from the backend.");
    return data;
}

function showMessage(id, message, type = "info") {
    const element = $(id);
    element.textContent = message;
    element.className = `message ${type}`;
    element.hidden = !message;
}

function formatDateTime(value) {
    return value ? String(value).replace("T", " ").slice(0, 16) : "—";
}

// datetime-local supplies a wall time, not a UTC timestamp. Preserve it.
function toApiTime(value) {
    return value.length === 16 ? `${value}:00` : value;
}

function validateTimeRange(start, end, required = false) {
    if (!start && !end && !required) return;
    if (!start || !end) throw new Error("Please enter both start and end times.");
    const pattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/;
    if (!pattern.test(toApiTime(start)) || !pattern.test(toApiTime(end)) || Number(start.slice(0, 4)) < 1000 || Number(end.slice(0, 4)) < 1000) {
        throw new Error("Please enter valid dates between years 1000 and 9999.");
    }
    if (toApiTime(start) >= toApiTime(end)) throw new Error("End time must be later than start time.");
}

function validId(value) {
    return Number.isInteger(value) && value > 0 && value <= 2147483647;
}

function createStatusBadge(status) {
    const badge = document.createElement("span");
    const className = String(status || "unknown").toLowerCase().replace(/[^a-z0-9]+/g, "-");
    badge.className = `status-badge status-${className}`;
    badge.textContent = status || "Unknown";
    return badge;
}

function appendCell(row, value) {
    const cell = row.insertCell();
    if (value instanceof Node) cell.appendChild(value);
    else cell.textContent = value ?? "—";
}

function showEmptyTable(body, columns, message) {
    body.replaceChildren();
    const cell = body.insertRow().insertCell();
    cell.colSpan = columns;
    cell.className = "empty-row";
    cell.textContent = message;
}

function populateSelect(id, entries, placeholder) {
    const select = $(id);
    const previous = select.value;
    select.replaceChildren(new Option(placeholder, ""));
    entries.forEach(([value, label]) => select.add(new Option(label, String(value))));
    if ([...select.options].some(option => option.value === previous)) select.value = previous;
}

// Page navigation
const pageTitles = {
    dashboard: "Dashboard", equipment: "Equipment Search", booking: "Book Equipment",
    reservations: "Reservations", users: "User Management", maintenance: "Maintenance Management",
    "equipment-analytics": "Equipment Analytics", "user-analytics": "User Analytics"
};
let currentPage = "dashboard";
let navigationId = 0;

async function showPage(pageId) {
    const target = $(pageId);
    if (!target || !Object.hasOwn(pageTitles, pageId)) return;
    currentPage = pageId;
    const thisNavigation = ++navigationId;
    document.querySelectorAll(".page").forEach(page => {
        const active = page === target;
        page.hidden = !active;
        page.classList.toggle("active", active);
    });
    document.querySelectorAll(".nav-item").forEach(item => {
        const active = item.dataset.page === pageId;
        item.classList.toggle("active", active);
        if (active) item.setAttribute("aria-current", "page");
        else item.removeAttribute("aria-current");
    });
    $("page-title").textContent = pageTitles[pageId];
    window.scrollTo(0, 0);
    switch (pageId) {
        case "dashboard": await loadDashboard(); break;
        case "equipment": await loadEquipmentPage(); break;
        case "booking": await loadBookingEquipment(); break;
        case "reservations": await loadReservations(); break;
    }
    return thisNavigation === navigationId;
}
document.querySelectorAll("[data-page]").forEach(button => {
    button.addEventListener("click", () => showPage(button.dataset.page));
});

// Dashboard: fresh database reads on page entry, refresh and booking success.
let dashboardRequestId = 0;
async function loadDashboard() {
    const requestId = ++dashboardRequestId;
    const statIds = ["total-equipment", "available-equipment", "maintenance-equipment", "total-reservations"];
    statIds.forEach(id => $(id).textContent = "—");
    showMessage("dashboard-message", "Loading database information...");
    try {
        const [equipment, reservations] = await Promise.all([getList("/equipment"), getList("/reservations")]);
        if (requestId !== dashboardRequestId) return;
        $("total-equipment").textContent = equipment.length;
        $("available-equipment").textContent = equipment.filter(item => item.equipmentStatus === "Available").length;
        $("maintenance-equipment").textContent = equipment.filter(item => item.equipmentStatus === "Maintenance").length;
        $("total-reservations").textContent = reservations.length;
        const time = new Date().toLocaleTimeString("en-CA", { timeZone: "America/Toronto" });
        showMessage("dashboard-message", `Connected to database | Last updated: ${time} (London, ON)`, "success");
    } catch (error) {
        if (requestId === dashboardRequestId) showMessage("dashboard-message", error.message, "error");
    }
}
$("refresh-dashboard").addEventListener("click", loadDashboard);

// Equipment search: server filters name, category, location and time range.
// Status is filtered client-side against actual returned records.
let equipmentPageRequestId = 0;
let equipmentRequestId = 0;
async function loadEquipmentPage() {
    const requestId = ++equipmentPageRequestId;
    showMessage("equipment-message", "Loading equipment...");
    try {
        const equipment = await getList("/equipment");
        if (requestId !== equipmentPageRequestId || currentPage !== "equipment") return;
        const categories = new Map();
        const locations = new Map();
        const statuses = new Set();
        equipment.forEach(item => {
            categories.set(item.categoryId, item.categoryName);
            locations.set(item.locationId, `${item.buildingName} - Room ${item.roomNumber}`);
            if (item.equipmentStatus) statuses.add(item.equipmentStatus);
        });
        populateSelect("search-category", [...categories.entries()], "All Categories");
        populateSelect("search-location", [...locations.entries()], "All Locations");
        populateSelect("search-status", [...statuses].sort().map(status => [status, status]), "All Statuses");
        await searchEquipment();
    } catch (error) {
        if (requestId !== equipmentPageRequestId || currentPage !== "equipment") return;
        showEmptyTable($("equipment-table-body"), 6, "Unable to load equipment.");
        showMessage("equipment-message", error.message, "error");
    }
}

async function searchEquipment() {
    const requestId = ++equipmentRequestId;
    const name = $("search-name").value.trim();
    const categoryId = $("search-category").value;
    const locationId = $("search-location").value;
    const status = $("search-status").value;
    const start = $("search-start").value;
    const end = $("search-end").value;
    const body = $("equipment-table-body");
    try {
        validateTimeRange(start, end);
        const params = new URLSearchParams();
        if (name) params.set("name", name);
        if (categoryId) params.set("categoryId", categoryId);
        if (locationId) params.set("locationId", locationId);
        if (start && end) {
            params.set("startTime", toApiTime(start));
            params.set("endTime", toApiTime(end));
        }
        showMessage("equipment-message", "Searching equipment...");
        showEmptyTable(body, 6, "Searching...");
        let equipment = await getList("/equipment", params);
        if (requestId !== equipmentRequestId) return;
        if (status) equipment = equipment.filter(item => item.equipmentStatus === status);
        renderEquipmentTable(equipment, start, end);
        showMessage("equipment-message", `${equipment.length} equipment record(s) found.`, "success");
    } catch (error) {
        if (requestId !== equipmentRequestId) return;
        showEmptyTable(body, 6, "No results displayed.");
        showMessage("equipment-message", error.message, "error");
    }
}

function renderEquipmentTable(equipment, start, end) {
    const body = $("equipment-table-body");
    body.replaceChildren();
    if (!equipment.length) return showEmptyTable(body, 6, "No equipment found.");
    equipment.forEach(item => {
        const row = body.insertRow();
        appendCell(row, item.equipmentId);
        appendCell(row, item.equipmentName);
        appendCell(row, item.categoryName);
        appendCell(row, `${item.buildingName} - Room ${item.roomNumber}`);
        appendCell(row, createStatusBadge(item.equipmentStatus));
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = "Book";
        button.className = "btn-primary btn-small";
        button.disabled = item.equipmentStatus !== "Available";
        button.addEventListener("click", async () => {
            if (bookingInProgress) return;
            const stillOnPage = await showPage("booking");
            if (!stillOnPage || currentPage !== "booking") return;
            $("booking-equipment").value = String(item.equipmentId);
            $("booking-start").value = start;
            $("booking-end").value = end;
            if (!$("booking-equipment").value && !$("booking-message").classList.contains("error")) {
                showMessage("booking-message", "This equipment is no longer available. Please select another item.", "error");
            }
        });
        appendCell(row, button);
    });
}
$("equipment-search-form").addEventListener("submit", event => { event.preventDefault(); searchEquipment(); });
$("equipment-search-form").addEventListener("reset", () => setTimeout(searchEquipment, 0));

// Create reservation through existing POST endpoint. The backend is authoritative
// for conflicts, equipment availability and user existence.
let bookingInProgress = false;
let bookingLoadId = 0;
const bookingSubmit = $("booking-form").querySelector('button[type="submit"]');
async function loadBookingEquipment() {
    if (bookingInProgress) return;
    const requestId = ++bookingLoadId;
    bookingSubmit.disabled = true;
    showMessage("booking-message", "Loading available equipment...");
    try {
        const equipment = await getList("/equipment");
        if (requestId !== bookingLoadId) return;
        const available = equipment.filter(item => item.equipmentStatus === "Available");
        populateSelect("booking-equipment", available.map(item => [item.equipmentId, `${item.equipmentName} (${item.categoryName})`]), "Select equipment");
        showMessage("booking-message", available.length ? "" : "No equipment is currently available.");
        bookingSubmit.disabled = available.length === 0;
    } catch (error) {
        if (requestId !== bookingLoadId) return;
        populateSelect("booking-equipment", [], "Unable to load equipment");
        showMessage("booking-message", error.message, "error");
    }
}

async function createReservation(event) {
    event.preventDefault();
    if (bookingInProgress || bookingSubmit.disabled) return;
    $("booking-result").hidden = true;
    const userId = Number($("booking-user").value);
    const equipmentId = Number($("booking-equipment").value);
    const start = $("booking-start").value;
    const end = $("booking-end").value;
    try {
        if (!validId(userId)) throw new Error("Please enter a valid User ID.");
        if (!validId(equipmentId)) throw new Error("Please select equipment.");
        validateTimeRange(start, end, true);
    } catch (error) {
        showMessage("booking-message", error.message, "error");
        return;
    }
    bookingInProgress = true;
    bookingSubmit.disabled = true;
    bookingSubmit.textContent = "Submitting...";
    const fields = [...$("booking-form").querySelectorAll("input, select")];
    fields.forEach(field => field.disabled = true);
    const equipmentLabel = $("booking-equipment").selectedOptions[0]?.textContent;
    showMessage("booking-message", "Creating reservation...");
    try {
        const result = await apiRequest("/reservations", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ userId, equipmentId, startTime: toApiTime(start), endTime: toApiTime(end) })
        });
        showMessage("booking-message", "Reservation successfully created.", "success");
        renderBookingResult(result, equipmentLabel);
        $("reservation-user").value = result.userId;
        $("reservation-status").value = "";
        $("booking-start").value = "";
        $("booking-end").value = "";
        // Re-fetch records; no local mock data or optimistic counts.
        await Promise.all([loadDashboard(), loadReservations()]);
    } catch (error) {
        showMessage("booking-message", `${error.message} If the connection was interrupted, check Reservations before retrying.`, "error");
    } finally {
        bookingInProgress = false;
        fields.forEach(field => field.disabled = false);
        bookingSubmit.disabled = false;
        bookingSubmit.textContent = "Confirm Reservation";
    }
}

function renderBookingResult(result, equipmentLabel) {
    const container = $("booking-result-content");
    container.replaceChildren();
    const details = [
        ["Reservation ID", result.reservationId], ["User ID", result.userId],
        ["Equipment", equipmentLabel || result.equipmentId],
        ["Start Time", formatDateTime(result.startTime)], ["End Time", formatDateTime(result.endTime)],
        ["Status", result.reservationStatus]
    ];
    details.forEach(([label, value]) => {
        const paragraph = document.createElement("p");
        const strong = document.createElement("strong");
        strong.textContent = `${label}: `;
        paragraph.append(strong, document.createTextNode(String(value ?? "—")));
        container.appendChild(paragraph);
    });
    $("booking-result").hidden = false;
}
$("booking-form").addEventListener("submit", createReservation);
$("view-booking-btn").addEventListener("click", () => showPage("reservations"));

// Reservation list: User ID sent to API, status filtered in browser.
let reservationRequestId = 0;
async function loadReservations() {
    const requestId = ++reservationRequestId;
    const userId = $("reservation-user").value;
    const status = $("reservation-status").value;
    const body = $("reservation-table-body");
    try {
        if (userId && !validId(Number(userId))) throw new Error("Please enter a valid User ID.");
        showMessage("reservation-message", "Loading reservations...");
        showEmptyTable(body, 6, "Loading...");
        const params = new URLSearchParams();
        if (userId) params.set("userId", userId);
        let reservations = await getList("/reservations", params);
        if (requestId !== reservationRequestId) return;
        if (status) reservations = reservations.filter(item => item.reservationStatus === status);
        renderReservations(reservations);
        showMessage("reservation-message", `${reservations.length} reservation record(s) found.`, "success");
    } catch (error) {
        if (requestId !== reservationRequestId) return;
        showEmptyTable(body, 6, "Unable to load reservations.");
        showMessage("reservation-message", error.message, "error");
    }
}
function renderReservations(reservations) {
    const body = $("reservation-table-body");
    body.replaceChildren();
    if (!reservations.length) return showEmptyTable(body, 6, "No reservations found.");
    reservations.forEach(item => {
        const row = body.insertRow();
        appendCell(row, item.reservationId);
        appendCell(row, item.userId);
        appendCell(row, item.equipmentName);
        appendCell(row, formatDateTime(item.startTime));
        appendCell(row, formatDateTime(item.endTime));
        appendCell(row, createStatusBadge(item.reservationStatus));
    });
}
$("reservation-filter-form").addEventListener("submit", event => { event.preventDefault(); loadReservations(); });
$("reservation-filter-form").addEventListener("reset", () => setTimeout(loadReservations, 0));

showPage("dashboard");
