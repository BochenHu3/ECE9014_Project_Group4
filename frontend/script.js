
// Page title configuration

const pageTitles = {
    dashboard: "Dashboard",
    equipment: "Equipment Search",
    booking: "Book Equipment",
    reservations: "My Reservations",
    users: "User Management",
    maintenance: "Maintenance Management",
    "equipment-analytics": "Equipment Analytics",
    "user-analytics": "User Analytics"
};


// Switch between pages

function showPage(pageId) {

    const targetPage = document.getElementById(pageId);

    if (!targetPage || !pageTitles[pageId]) {
        return;
    }

    // Hide all pages
    document.querySelectorAll(".page").forEach(page => {
        page.classList.remove("active");
    });

    // Display the selected page
    targetPage.classList.add("active");

    // Update sidebar active state
    document.querySelectorAll(".nav-item").forEach(item => {

        const isActive = item.dataset.page === pageId;

        item.classList.toggle("active", isActive);

        if (isActive) {
            item.setAttribute("aria-current", "page");
        } else {
            item.removeAttribute("aria-current");
        }

    });

    // Update the header title
    document.getElementById("page-title").textContent =
        pageTitles[pageId];

    // Scroll to the top
    window.scrollTo(0, 0);
}


// Add click events to navigation buttons

document.querySelectorAll("[data-page]").forEach(button => {

    button.addEventListener("click", () => {

        const pageId = button.dataset.page;

        showPage(pageId);

    });

});


// Display dashboard when the website starts

showPage("dashboard");
