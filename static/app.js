// Wishlist Manager
let currentFilter = 'all';
let wishlistData = { items: [], stats: {} };
let currentUser = null;

// ===== INIT =====
document.addEventListener('DOMContentLoaded', () => {
    loadCurrentUser();
    loadWishlist();
    loadLogs();
    loadShelves();
    loadSettings();
    loadMagazijn();
    setupEventListeners();

    setInterval(() => {
        loadWishlist();
        loadLogs();
        if (currentUser && currentUser.role === 'admin') loadMailCheckStatus();
    }, 30000);
});

async function loadCurrentUser() {
    try {
        const response = await fetch('/api/me');
        if (response.status === 401) { window.location.href = '/login'; return; }
        if (!response.ok) return;

        currentUser = await response.json();

        const sidebarUser = document.getElementById('sidebar-user');
        if (sidebarUser) sidebarUser.textContent = currentUser.username;

        const sidebarTitle = document.getElementById('sidebar-title');
        if (sidebarTitle) sidebarTitle.textContent = `Boekjes`;

        if (currentUser.role === 'admin') {
            const navAdmin = document.getElementById('nav-admin');
            if (navAdmin) navAdmin.style.display = '';
            const logsCard = document.getElementById('logs-card');
            if (logsCard) logsCard.style.display = '';
            loadUsersForAdmin();
            loadMailCheckStatus();
            const navSettings = document.getElementById('nav-settings');
            if (navSettings) navSettings.style.display = '';
            document.getElementById('token-row').style.display = '';
            loadToken();
        }
        if (currentUser.share_enabled) {
            document.getElementById('share-box').style.display = '';
        }
    } catch (error) {
        console.error('Error loading user:', error);
    }
}

let allUsers = [];

async function loadUsersForAdmin() {
    try {
        const response = await fetch('/api/admin/users');
        if (!response.ok) return;
        const data = await response.json();
        allUsers = data.users;

        const select = document.getElementById('onbehalf');
        const group = document.getElementById('onbehalf-group');
        if (!select || !group) return;

        data.users.forEach(user => {
            if (user.username === currentUser.username) return;
            const option = document.createElement('option');
            option.value = user.id;
            option.textContent = user.username;
            select.appendChild(option);
        });

        // Bij wijziging van user: update plank-dropdown met hun planken
        select.addEventListener('change', () => {
            const shelfSelect = document.getElementById('shelf');
            if (!shelfSelect) return;

            if (!select.value) {
                // Terug naar mezelf: toon alle planken
                loadShelves();
                return;
            }

            const targetUser = allUsers.find(u => u.id === parseInt(select.value));
            if (!targetUser || !targetUser.allowed_shelves) return;

            // Filter plank-dropdown naar planken van geselecteerde user
            const currentOptions = Array.from(shelfSelect.options).map(o => o.value);
            shelfSelect.innerHTML = '';
            targetUser.allowed_shelves.forEach(name => {
                const opt = document.createElement('option');
                opt.value = name;
                opt.textContent = name;
                shelfSelect.appendChild(opt);
            });
        });

        group.style.display = '';
    } catch (e) {}
}

// ===== EVENT LISTENERS =====
function setupEventListeners() {
    document.getElementById('add-form').addEventListener('submit', handleAddItem);
    ['author', 'title'].forEach(id => {
        document.getElementById(id).addEventListener('input', () => {
            clearTimeout(magazijnTimer);
            magazijnTimer = setTimeout(searchMagazijn, 300);
        });
    });

    document.querySelectorAll('.filter-tab').forEach(btn => {
        btn.addEventListener('click', (e) => {
            document.querySelectorAll('.filter-tab').forEach(b => b.classList.remove('active'));
            e.target.classList.add('active');
            currentFilter = e.target.dataset.status;
            renderWishlist();
        });
    });
}

// ===== SIDEBAR TOGGLE =====
function toggleSidebar() {
    document.getElementById('sidebar').classList.toggle('open');
    document.getElementById('sidebar-overlay').classList.toggle('open');
}

// ===== API CALLS =====
async function loadShelves() {
    try {
        const response = await fetch('/api/shelves');
        if (!response.ok) return;

        const data = await response.json();
        if (!data.configured || !data.shelves || data.shelves.length === 0) return;

        const select = document.getElementById('shelf');
        const group = document.getElementById('shelf-group');

        data.shelves.forEach(shelf => {
            const option = document.createElement('option');
            option.value = shelf.name;
            option.textContent = `${shelf.name} (${shelf.count})`;
            select.appendChild(option);
        });

        group.style.display = '';
    } catch (error) {
        console.error('Error loading shelves:', error);
    }
}

async function loadWishlist() {
    try {
        const response = await fetch('/api/wishlist');
        if (response.status === 401) { window.location.href = '/login'; return; }
        if (!response.ok) throw new Error('Laden mislukt');

        const text = await response.text();
        if (text === lastWishlistJson) return;  // niets veranderd: niet opnieuw tekenen (voorkomt knipperende covers)
        lastWishlistJson = text;
        wishlistData = JSON.parse(text);
        updateStats(wishlistData.stats);
        renderWishlist();
    } catch (error) {
        console.error('Error loading wishlist:', error);
        document.getElementById('wishlist-container').innerHTML = `
            <div class="empty-state">
                <h3>Fout bij laden</h3>
                <p>Kon wishlist niet laden</p>
            </div>`;
    } finally {
        document.getElementById('loading').style.display = 'none';
    }
}

async function loadLogs() {
    try {
        const response = await fetch('/api/logs?limit=20');
        if (!response.ok) return;
        const data = await response.json();
        renderLogs(data.logs);
    } catch (error) {
        console.error('Error loading logs:', error);
    }
}

async function handleAddItem(e) {
    e.preventDefault();
    const author = document.getElementById('author').value.trim();
    const title = document.getElementById('title').value.trim();
    const shelfSelect = document.getElementById('shelf');
    const shelfName = shelfSelect ? shelfSelect.value : '';
    const messageEl = document.getElementById('add-message');

    if (!author || !title) {
        showMessage(messageEl, 'Vul beide velden in', 'error');
        return;
    }

    const body = { author, title };
    if (shelfName) body.shelf_name = shelfName;

    // Admin kan voor een andere gebruiker toevoegen
    const onbehalfSelect = document.getElementById('onbehalf');
    if (onbehalfSelect && onbehalfSelect.value) {
        body.on_behalf_of = parseInt(onbehalfSelect.value);
    }

    try {
        const response = await fetch('/api/wishlist', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
            credentials: 'include'
        });

        const data = await response.json();

        if (response.ok) {
            const shelfMsg = shelfName ? ` \u2192 ${shelfName}` : '';
            showMessage(messageEl, `${author} - "${title}" toegevoegd!${shelfMsg}`, 'success');
            document.getElementById('add-form').reset();
            searchMagazijn();
            loadWishlist();
            loadLogs();
        } else {
            showMessage(messageEl, data.error || 'Toevoegen mislukt', 'error');
        }
    } catch (error) {
        showMessage(messageEl, 'Netwerkfout: ' + error.message, 'error');
    }
}

// ===== BOEK UIT EEN GEDEELDE POST =====
// Plak de link van een Instagram-post of kies een screenshot: de server geeft de
// herkende boeken terug, je vinkt aan welke je wilt en pas dan worden ze toegevoegd.
let shareBooks = [];

function setShareStatus(text) {
    const el = document.getElementById('share-status');
    el.textContent = text || '';
    el.style.display = text ? '' : 'none';
}

function resetShare() {
    shareBooks = [];
    document.getElementById('share-results').innerHTML = '';
    document.getElementById('share-actions').style.display = 'none';
    setShareStatus('');
}

// Verklein een foto in de browser: sneller te versturen en altijd een formaat dat de server leest
function shrinkImage(file, maxSide = 1600) {
    return new Promise((resolve, reject) => {
        const img = new Image();
        const url = URL.createObjectURL(file);
        img.onload = () => {
            const scale = Math.min(1, maxSide / Math.max(img.width, img.height));
            const canvas = document.createElement('canvas');
            canvas.width = Math.round(img.width * scale);
            canvas.height = Math.round(img.height * scale);
            canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
            URL.revokeObjectURL(url);
            canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error('Afbeelding kon niet gelezen worden')),
                'image/jpeg', 0.85);
        };
        img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('Afbeelding kon niet gelezen worden')); };
        img.src = url;
    });
}

async function recognizeShare(body, headers) {
    const submit = document.getElementById('share-submit');
    resetShare();
    setShareStatus('Bezig met herkennen… dit duurt een paar seconden.');
    submit.disabled = true;
    try {
        const response = await fetch('/api/wishlist/from-share', {
            method: 'POST', headers, body, credentials: 'include'
        });
        const data = await response.json();
        if (!response.ok) { setShareStatus(data.message || data.error || 'Herkennen mislukt'); return; }
        renderShareBooks(data);
    } catch (error) {
        setShareStatus('Netwerkfout: ' + error.message);
    } finally {
        submit.disabled = false;
    }
}

function renderShareBooks(data) {
    shareBooks = data.books || [];
    setShareStatus(data.message);
    const resultsEl = document.getElementById('share-results');
    resultsEl.innerHTML = shareBooks.map((book, i) => `
        <div class="magazijn-row">
            <label class="share-book">
                <input type="checkbox" data-share-index="${i}" ${book.on_wishlist ? 'disabled' : 'checked'}>
                <span class="magazijn-book">
                    <strong>${escapeHtml(book.title)}</strong>
                    <span>${escapeHtml(book.author)}</span>
                </span>
            </label>
            <span class="share-note">${book.on_wishlist ? 'Staat al op de wishlist'
                : book.in_magazijn ? 'Ligt in het magazijn' : ''}</span>
        </div>`).join('');
    const selectable = shareBooks.some(book => !book.on_wishlist);
    document.getElementById('share-actions').style.display = selectable ? '' : 'none';
}

async function addShareBooks() {
    const chosen = [...document.querySelectorAll('#share-results input:checked')]
        .map(box => shareBooks[parseInt(box.dataset.shareIndex)])
        .map(book => ({ author: book.author, title: book.title }));
    const messageEl = document.getElementById('add-message');
    if (chosen.length === 0) { showMessage(messageEl, 'Vink minstens één boek aan', 'error'); return; }

    const body = { books: chosen };
    const shelfName = document.getElementById('shelf').value;
    if (shelfName) body.shelf_name = shelfName;

    const button = document.getElementById('share-add');
    button.disabled = true;
    try {
        const response = await fetch('/api/wishlist/from-share', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
            credentials: 'include'
        });
        const data = await response.json();
        showMessage(messageEl, data.message || data.error || 'Toevoegen mislukt', response.ok ? 'success' : 'error');
        if (response.ok) {
            resetShare();
            document.getElementById('share-url').value = '';
            loadWishlist();
            loadLogs();
        }
    } catch (error) {
        showMessage(messageEl, 'Netwerkfout: ' + error.message, 'error');
    } finally {
        button.disabled = false;
    }
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('share-form').addEventListener('submit', (e) => {
        e.preventDefault();
        const url = document.getElementById('share-url').value.trim();
        if (!url) { setShareStatus('Plak eerst de link van de post.'); return; }
        recognizeShare(JSON.stringify({ url }), { 'Content-Type': 'application/json' });
    });
    document.getElementById('share-file').addEventListener('change', async (e) => {
        const file = e.target.files[0];
        e.target.value = '';
        if (!file) return;
        try {
            const form = new FormData();
            form.append('image', await shrinkImage(file), 'screenshot.jpg');
            recognizeShare(form, {});
        } catch (error) {
            setShareStatus(error.message);
        }
    });
    document.getElementById('share-add').addEventListener('click', addShareBooks);
    document.getElementById('share-cancel').addEventListener('click', resetShare);
});

// ===== MAGAZIJN =====
// Eén formulier: terwijl je auteur of titel typt verschijnen de boeken die al in het
// magazijn liggen. Kies er een, of voeg de wens gewoon toe (dan zoekt de worker verder).
let magazijnEnabled = false;
let magazijnTimer = null;
let magazijnSeq = 0;

async function loadMagazijn() {
    try {
        const response = await fetch('/api/magazijn');
        if (!response.ok) return;
        const data = await response.json();
        if (!data.enabled || !data.total) return;

        magazijnEnabled = true;
        const aantal = data.total === 1 ? 'ligt 1 boek' : `liggen ${data.total} boeken`;
        document.getElementById('magazijn-intro').dataset.standaard =
            `In het magazijn ${aantal}. Typ een auteur of titel: wat er ligt verschijnt hier en staat na aanvragen direct in de bibliotheek.`;
        document.getElementById('magazijn-intro').textContent = document.getElementById('magazijn-intro').dataset.standaard;
        document.getElementById('magazijn-box').style.display = '';
    } catch (error) {
        console.error('Error loading magazijn:', error);
    }
}

async function searchMagazijn() {
    if (!magazijnEnabled) return;
    const introEl = document.getElementById('magazijn-intro');
    const resultsEl = document.getElementById('magazijn-results');
    const query = (document.getElementById('author').value + ' ' + document.getElementById('title').value).trim();
    const seq = ++magazijnSeq;

    if (query.length < 2) {
        resultsEl.innerHTML = '';
        introEl.textContent = introEl.dataset.standaard;
        return;
    }

    try {
        const response = await fetch('/api/magazijn?q=' + encodeURIComponent(query));
        if (!response.ok) throw new Error('Zoeken mislukt');
        const data = await response.json();
        if (seq !== magazijnSeq) return;  // er is intussen verder getypt

        if (data.results.length === 0) {
            resultsEl.innerHTML = '';
            introEl.textContent = 'Niet in het magazijn. Voeg het boek toe, dan zoeken we verder.';
            return;
        }

        introEl.textContent = data.results.length === 1
            ? 'Dit boek ligt in het magazijn:'
            : `Deze ${data.results.length} boeken liggen in het magazijn:`;
        resultsEl.innerHTML = data.results.map(book => `
            <div class="magazijn-row">
                <div class="magazijn-book">
                    <strong>${escapeHtml(book.title)}</strong>
                    <span>${escapeHtml(book.author || 'Onbekende auteur')}</span>
                </div>
                <button type="button" class="card-btn" data-magazijn-id="${book.id}">Aanvragen</button>
            </div>`).join('');

        resultsEl.querySelectorAll('button[data-magazijn-id]').forEach(btn => {
            btn.addEventListener('click', () => requestFromMagazijn(btn));
        });
    } catch (error) {
        console.error('Error searching magazijn:', error);
    }
}

async function requestFromMagazijn(btn) {
    const messageEl = document.getElementById('add-message');
    const body = { magazijn_id: parseInt(btn.dataset.magazijnId) };

    // Plank en gebruiker uit hetzelfde formulier
    const shelfSelect = document.getElementById('shelf');
    if (shelfSelect && shelfSelect.value) body.shelf_name = shelfSelect.value;
    const onbehalfSelect = document.getElementById('onbehalf');
    if (onbehalfSelect && onbehalfSelect.value) body.on_behalf_of = parseInt(onbehalfSelect.value);

    btn.disabled = true;
    try {
        const response = await fetch('/api/wishlist', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
            credentials: 'include'
        });
        const data = await response.json();

        if (response.ok) {
            btn.textContent = 'Aangevraagd';
            const shelfMsg = data.item.shelf_name ? ` \u2192 ${data.item.shelf_name}` : '';
            showMessage(messageEl, `"${data.item.title}" is aangevraagd${shelfMsg}`, 'success');
            loadWishlist();
            loadLogs();
        } else {
            btn.disabled = false;
            showMessage(messageEl, data.error || 'Aanvragen mislukt', 'error');
        }
    } catch (error) {
        btn.disabled = false;
        showMessage(messageEl, 'Netwerkfout: ' + error.message, 'error');
    }
}

async function deleteItem(itemId, title) {
    if (!confirm(`"${title}" verwijderen?`)) return;

    try {
        const response = await fetch(`/api/wishlist/${itemId}`, { method: 'DELETE' });
        if (response.ok) { loadWishlist(); loadLogs(); }
        else alert('Verwijderen mislukt');
    } catch (error) {
        alert('Netwerkfout: ' + error.message);
    }
}

async function startSearchNow() {
    const btn = document.getElementById('btn-search-now');
    btn.disabled = true;
    const origText = btn.innerHTML;
    btn.innerHTML = '<svg viewBox="0 0 20 20" width="16" height="16"><circle cx="10" cy="10" r="8" fill="none" stroke="currentColor" stroke-width="2" stroke-dasharray="20" stroke-dashoffset="0"><animateTransform attributeName="transform" type="rotate" dur="0.8s" from="0 10 10" to="360 10 10" repeatCount="indefinite"/></circle></svg> Bezig...';

    try {
        const response = await fetch('/api/search/start', {
            method: 'POST',
            credentials: 'include'
        });

        if (response.ok) {
            loadWishlist();
            loadLogs();
        } else {
            const data = await response.json();
            alert(data.error || 'Zoekactie starten mislukt');
        }
    } catch (error) {
        alert('Netwerkfout: ' + error.message);
    } finally {
        setTimeout(() => {
            btn.disabled = false;
            btn.innerHTML = origText;
        }, 3000);
    }
}

async function checkCalibreNow() {
    const btn = document.getElementById('btn-calibre-check');
    btn.disabled = true;
    const origText = btn.innerHTML;
    btn.innerHTML = '<svg viewBox="0 0 20 20" width="16" height="16"><circle cx="10" cy="10" r="8" fill="none" stroke="currentColor" stroke-width="2" stroke-dasharray="20" stroke-dashoffset="0"><animateTransform attributeName="transform" type="rotate" dur="0.8s" from="0 10 10" to="360 10 10" repeatCount="indefinite"/></circle></svg> Bezig...';

    try {
        const response = await fetch('/api/calibre/check', {
            method: 'POST',
            credentials: 'include'
        });

        if (response.ok) {
            loadWishlist();
            loadLogs();
        } else {
            const data = await response.json();
            alert(data.error || 'Calibre-Web check starten mislukt');
        }
    } catch (error) {
        alert('Netwerkfout: ' + error.message);
    } finally {
        setTimeout(() => {
            btn.disabled = false;
            btn.innerHTML = origText;
        }, 3000);
    }
}

async function retrySearch(itemId) {
    try {
        const response = await fetch(`/api/wishlist/${itemId}/retry`, {
            method: 'POST',
            credentials: 'include'
        });
        if (response.ok) { loadWishlist(); loadLogs(); }
        else {
            const data = await response.json();
            alert(data.error || 'Opnieuw zoeken mislukt');
        }
    } catch (error) {
        alert('Netwerkfout: ' + error.message);
    }
}

async function deleteAllFound() {
    const doneItems = wishlistData.items.filter(item =>
        item.status === 'done' || item.status === 'shelved'
    );

    if (doneItems.length === 0) {
        alert('Geen afgeronde items om te verwijderen');
        return;
    }

    if (!confirm(`${doneItems.length} afgeronde item(s) verwijderen?`)) return;

    try {
        let totalDeleted = 0;
        for (const status of ['done', 'shelved']) {
            const response = await fetch('/api/wishlist/bulk-delete', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status }),
                credentials: 'include'
            });
            if (response.ok) {
                const data = await response.json();
                totalDeleted += data.deleted;
            }
        }
        loadWishlist();
        loadLogs();
    } catch (error) {
        alert('Netwerkfout: ' + error.message);
    }
}

// ===== SETTINGS =====
function toggleSettings(show) {
    const panel = document.getElementById('settings-panel');
    panel.style.display = (show === true || panel.style.display === 'none') ? '' : 'none';
}

// Persoonlijk token voor de iOS-Opdracht (alleen beheerder)
async function loadToken() {
    try {
        const response = await fetch('/api/me/token');
        if (!response.ok) return;
        showTokenState(await response.json());
    } catch (error) {
        console.error('Error loading token:', error);
    }
}

function showTokenState(state) {
    const status = document.getElementById('token-status');
    status.textContent = state.has_token
        ? `Er is een token, gemaakt op ${formatDate(state.created)}. Kwijt? Maak een nieuw token; het oude vervalt dan.`
        : 'Hiermee zet de Opdracht op je iPhone een boek uit Instagram op je wishlist.';
    document.getElementById('token-create').textContent = state.has_token ? 'Nieuw token' : 'Token maken';
    document.getElementById('token-revoke').style.display = state.has_token ? '' : 'none';
}

async function createToken() {
    const hasToken = document.getElementById('token-revoke').style.display !== 'none';
    if (hasToken && !confirm('Een nieuw token maken? Het oude token werkt daarna niet meer.')) return;
    try {
        const response = await fetch('/api/me/token', { method: 'POST', credentials: 'include' });
        const data = await response.json();
        if (!response.ok) { alert(data.error || 'Token maken mislukt'); return; }
        showTokenState({ has_token: true, created: new Date().toISOString() });
        document.getElementById('token-value').textContent = data.token;
        document.getElementById('token-reveal').style.display = '';
        document.getElementById('token-status').textContent =
            'Kopieer het token nu en zet het in de Opdracht. Het wordt hierna niet meer getoond.';
    } catch (error) {
        alert('Netwerkfout: ' + error.message);
    }
}

async function revokeToken() {
    if (!confirm('Token intrekken? De Opdracht werkt dan niet meer tot je een nieuw token maakt.')) return;
    try {
        const response = await fetch('/api/me/token', { method: 'DELETE', credentials: 'include' });
        if (!response.ok) { alert('Intrekken mislukt'); return; }
        document.getElementById('token-reveal').style.display = 'none';
        showTokenState({ has_token: false });
    } catch (error) {
        alert('Netwerkfout: ' + error.message);
    }
}

async function copyToken() {
    const token = document.getElementById('token-value').textContent;
    try {
        await navigator.clipboard.writeText(token);
        document.getElementById('token-status').textContent = 'Token gekopieerd.';
    } catch (error) {
        alert('Kopiëren lukte niet; selecteer het token en kopieer het zelf.');
    }
}

async function loadSettings() {
    try {
        const response = await fetch('/api/settings');
        if (!response.ok) return;
        const data = await response.json();
        document.getElementById('setting-logging').checked = data.logging_enabled;
    } catch (error) {
        console.error('Error loading settings:', error);
    }
}

async function saveSetting(key, value) {
    try {
        const response = await fetch('/api/settings', {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ [key]: value }),
            credentials: 'include'
        });
        if (!response.ok) alert('Instelling opslaan mislukt');
    } catch (error) {
        alert('Netwerkfout: ' + error.message);
    }
}

// ===== RENDER FUNCTIONS =====
function updateStats(stats) {
    document.getElementById('stat-total').textContent = stats.total || 0;
    document.getElementById('stat-pending').textContent = stats.pending || 0;
    document.getElementById('stat-searching').textContent = stats.searching || 0;
    document.getElementById('stat-found').textContent =
        (stats.found || 0) + (stats.imported || 0) + (stats.done || 0) + (stats.shelved || 0);
}

function getStatusText(status) {
    return {
        'pending': 'Pending',
        'searching': 'Searching',
        'found': 'Found',
        'imported': 'Imported',
        'done': 'Done',
        'shelved': 'Shelved',
        'shelf_failed': 'Shelf failed',
        'failed': 'Failed',
        'stuck': 'Stuck'
    }[status] || status;
}

function getCoverGradient(title) {
    // Generate a consistent color based on title
    let hash = 0;
    for (let i = 0; i < (title || '').length; i++) {
        hash = title.charCodeAt(i) + ((hash << 5) - hash);
    }
    const gradients = [
        'linear-gradient(135deg, #e6f7f5 0%, #d1eef9 100%)',
        'linear-gradient(135deg, #fdf0ea 0%, #fce4d6 100%)',
        'linear-gradient(135deg, #e8f1fb 0%, #d6e5f5 100%)',
        'linear-gradient(135deg, #f3e8f9 0%, #e8d5f0 100%)',
        'linear-gradient(135deg, #e8f5e9 0%, #c8e6c9 100%)',
        'linear-gradient(135deg, #fff3e0 0%, #ffe0b2 100%)',
    ];
    return gradients[Math.abs(hash) % gradients.length];
}

function renderWishlist() {
    const container = document.getElementById('wishlist-container');

    let items = wishlistData.items;
    if (currentFilter !== 'all') {
        items = items.filter(item => item.status === currentFilter);
    }

    if (items.length === 0) {
        container.innerHTML = `
            <div class="empty-state">
                <h3>Geen items</h3>
                <p>${currentFilter === 'all' ? 'Voeg je eerste boek toe!' : `Geen items met status "${currentFilter}"`}</p>
            </div>`;
        return;
    }

    const doneStatuses = ['done', 'shelved'];
    const activeItems = items.filter(item => !doneStatuses.includes(item.status));
    const doneItems = items.filter(item => doneStatuses.includes(item.status));

    const renderCard = (item) => {
        const gradient = getCoverGradient(item.title);
        const addedBy = item.added_by ? `<span class="meta-tag"><svg viewBox="0 0 20 20" fill="currentColor"><path fill-rule="evenodd" d="M10 9a3 3 0 100-6 3 3 0 000 6zm-7 9a7 7 0 1114 0H3z" clip-rule="evenodd"/></svg>${escapeHtml(item.added_by)}</span>` : '';
        const shelfTag = item.shelf_name ? `<span class="meta-tag shelf-tag"><svg viewBox="0 0 20 20" fill="currentColor"><path d="M9 4.804A7.968 7.968 0 005.5 4c-1.255 0-2.443.29-3.5.804v10A7.969 7.969 0 015.5 14c1.669 0 3.218.51 4.5 1.385A7.962 7.962 0 0114.5 14c1.255 0 2.443.29 3.5.804v-10A7.968 7.968 0 0014.5 4c-1.255 0-2.443.29-3.5.804V15a1 1 0 11-2 0V4.804z"/></svg>${escapeHtml(item.shelf_name)}</span>` : '';

        let actionBtns = '';
        if (item.status !== 'searching') {
            actionBtns += `<button class="card-btn" onclick="event.stopPropagation();retrySearch(${item.id})"><svg viewBox="0 0 20 20" fill="currentColor"><path fill-rule="evenodd" d="M4 2a1 1 0 011 1v2.101a7.002 7.002 0 0111.601 2.566 1 1 0 11-1.885.666A5.002 5.002 0 005.999 7H9a1 1 0 010 2H4a1 1 0 01-1-1V3a1 1 0 011-1zm.008 9.057a1 1 0 011.276.61A5.002 5.002 0 0014.001 13H11a1 1 0 110-2h5a1 1 0 011 1v5a1 1 0 11-2 0v-2.101a7.002 7.002 0 01-11.601-2.566 1 1 0 01.61-1.276z" clip-rule="evenodd"/></svg>Search again</button>`;
        }
        actionBtns += `<button class="card-btn btn-delete" onclick="event.stopPropagation();deleteItem(${item.id}, '${escapeHtml(item.title)}')"><svg viewBox="0 0 20 20" fill="currentColor"><path fill-rule="evenodd" d="M9 2a1 1 0 00-.894.553L7.382 4H4a1 1 0 000 2v10a2 2 0 002 2h8a2 2 0 002-2V6a1 1 0 100-2h-3.382l-.724-1.447A1 1 0 0011 2H9zM7 8a1 1 0 012 0v6a1 1 0 11-2 0V8zm5-1a1 1 0 00-1 1v6a1 1 0 102 0V8a1 1 0 00-1-1z" clip-rule="evenodd"/></svg>Delete</button>`;

        return `
        <div class="book-card" onclick="openEditModal(${item.id})" data-item='${JSON.stringify({id:item.id,author:item.author,title:item.title,shelf_name:item.shelf_name||''})}'>
            <div class="book-cover" data-item-id="${item.id}" style="background: ${gradient}">
                <div class="book-cover-placeholder">
                    <div class="generated-cover">
                        <div class="generated-title">${escapeHtml(item.title)}</div>
                        <div class="generated-author">${escapeHtml(item.author)}</div>
                    </div>
                </div>
                <span class="status-pill status-${item.status}">${getStatusText(item.status)}</span>
            </div>
            <div class="book-info">
                <div class="book-title">${escapeHtml(item.title)}</div>
                <div class="book-author">${escapeHtml(item.author)}</div>
                <div class="book-meta">
                    ${shelfTag}
                    ${addedBy}
                </div>
            </div>
            <div class="book-footer">
                <span class="book-date">ADDED ${formatDate(item.added_date).toUpperCase()}</span>
                <div class="book-actions">
                    ${actionBtns}
                </div>
            </div>
        </div>`;
    };

    let html = '';

    if (activeItems.length > 0) {
        html += activeItems.map(renderCard).join('');
    }

    if (activeItems.length > 0 && doneItems.length > 0) {
        html += '<div class="grid-separator">Gevonden</div>';
    }

    if (doneItems.length > 0) {
        html += doneItems.map(renderCard).join('');
    }

    container.innerHTML = html;
    loadCovers();
}

// ===== COVER LOADING =====
const coverCache = new Map();
const loadedCoverUrls = new Set();  // al eens geladen: direct tonen, zonder fade-in
let lastWishlistJson = null;

function loadCovers() {
    const coverEls = document.querySelectorAll('.book-cover[data-item-id]');

    coverEls.forEach(el => {
        const itemId = el.dataset.itemId;
        if (!itemId) return;

        // Check in-memory cache
        if (coverCache.has(itemId)) {
            const url = coverCache.get(itemId);
            if (url) applyCover(el, url);
            return;
        }

        // Fetch van backend (parallel, niet sequentieel)
        fetch(`/api/cover/${itemId}`)
            .then(resp => resp.ok ? resp.json() : null)
            .then(data => {
                if (!data) return;
                coverCache.set(itemId, data.cover_url);
                if (data.cover_url) {
                    applyCover(el, data.cover_url);
                }
            })
            .catch(() => {});
    });
}

function applyCover(el, url) {
    const show = () => {
        el.style.backgroundImage = `url('${url}')`;
        el.style.backgroundSize = 'contain';
        el.style.backgroundPosition = 'center';
        el.style.backgroundRepeat = 'no-repeat';
        el.style.backgroundColor = '#f8f8f8';
        const placeholder = el.querySelector('.book-cover-placeholder');
        if (placeholder) placeholder.style.display = 'none';
    };
    if (loadedCoverUrls.has(url)) {
        show();  // staat al in de browsercache: meteen tonen
        return;
    }
    const img = new Image();
    img.onload = () => { loadedCoverUrls.add(url); show(); };
    img.src = url;
}

// ===== MAILCHECK (alleen admin) =====
let mailCheckPoll = null;

function describeMailCheck(state) {
    if (!state.configured) return { text: 'E-mail niet geconfigureerd', error: true };
    if (state.pending) return { text: 'Check aangevraagd, wacht op mailmonitor...', error: false };
    const last = state.last_check;
    if (!last) return { text: 'Nog geen check uitgevoerd', error: false };
    const when = formatDateTime(last.at);
    if (last.error) return { text: `Laatste check ${when} mislukt: ${last.error}`, error: true };
    const how = last.trigger === 'handmatig' ? 'handmatig' : 'automatisch';
    const found = last.found === 1 ? '1 nieuwe mail' : `${last.found} nieuwe mails`;
    return { text: `Laatste check ${when} (${how}): ${found}`, error: false };
}

function showMailCheckState(state) {
    const el = document.getElementById('mail-check-status');
    const btn = document.getElementById('mail-check-btn');
    if (!el || !btn) return;
    const d = describeMailCheck(state);
    el.textContent = d.text;
    el.classList.toggle('error', d.error);
    btn.disabled = !state.configured || state.pending;
}

async function loadMailCheckStatus() {
    try {
        const resp = await fetch('/api/admin/email-check');
        if (!resp.ok) return null;
        const state = await resp.json();
        showMailCheckState(state);
        return state;
    } catch (e) {
        return null;
    }
}

async function requestMailCheck() {
    const el = document.getElementById('mail-check-status');
    const btn = document.getElementById('mail-check-btn');
    btn.disabled = true;
    try {
        const resp = await fetch('/api/admin/email-check', { method: 'POST' });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
            el.textContent = data.error || 'Aanvragen mislukt';
            el.classList.add('error');
            btn.disabled = false;
            return;
        }
        showMailCheckState(data);
        const requestedAt = (data.last_check || {}).at || null;

        // Wacht tot de monitor de check gedraaid heeft (max ~60s), ververs dan de lijst
        clearInterval(mailCheckPoll);
        let tries = 0;
        mailCheckPoll = setInterval(async () => {
            tries++;
            const state = await loadMailCheckStatus();
            const done = state && !state.pending && (state.last_check || {}).at !== requestedAt;
            if (done || tries >= 30) {
                clearInterval(mailCheckPoll);
                if (!done && state) {
                    el.textContent = 'Mailmonitor reageert niet, draait de container nog?';
                    el.classList.add('error');
                    btn.disabled = false;
                }
                loadWishlist();
                loadLogs();
            }
        }, 2000);
    } catch (e) {
        el.textContent = 'Netwerkfout';
        el.classList.add('error');
        btn.disabled = false;
    }
}

function renderLogs(logs) {
    const container = document.getElementById('logs-container');

    if (!logs || logs.length === 0) {
        container.innerHTML = '<div class="empty-state"><p>Nog geen activiteit</p></div>';
        return;
    }

    container.innerHTML = logs.slice(0, 10).map(log => `
        <div class="log-entry log-${log.level}">
            <span class="log-time">${formatDateTime(log.timestamp)}</span>
            ${log.author ? `<span class="log-item">${escapeHtml(log.author)} - "${escapeHtml(log.title)}":</span>` : ''}
            <span>${escapeHtml(log.message)}</span>
        </div>
    `).join('');
}

// ===== EDIT MODAL =====
let editingItemId = null;

function openEditModal(itemId) {
    const item = wishlistData.items.find(i => i.id === itemId);
    if (!item) return;

    editingItemId = itemId;
    document.getElementById('edit-id').value = itemId;
    document.getElementById('edit-author').value = item.author || '';
    document.getElementById('edit-title').value = item.title || '';

    // Vul plank dropdown met dezelfde opties als het add-formulier
    const editShelf = document.getElementById('edit-shelf');
    const addShelf = document.getElementById('shelf');
    editShelf.innerHTML = '<option value="">— Geen —</option>';
    for (const opt of addShelf.options) {
        if (opt.value) {
            const newOpt = document.createElement('option');
            newOpt.value = opt.value;
            newOpt.textContent = opt.textContent;
            if (opt.value === (item.shelf_name || '')) newOpt.selected = true;
            editShelf.appendChild(newOpt);
        }
    }

    const hasCover = !!coverCache.get(String(itemId));
    const lockBox = document.getElementById('edit-cover-locked');
    const noCoverBox = document.getElementById('edit-no-cover');
    noCoverBox.checked = !!item.cover_skip;
    lockBox.checked = !!item.cover_locked;
    lockBox.disabled = !hasCover && !item.cover_locked;
    lockBox.closest('label').style.opacity = lockBox.disabled ? '0.5' : '';
    // Elkaar uitsluitend: een cover kan niet tegelijk 'klopt' en 'geen cover' zijn
    lockBox.onchange = () => { if (lockBox.checked) noCoverBox.checked = false; };
    noCoverBox.onchange = () => { if (noCoverBox.checked) lockBox.checked = false; };

    document.getElementById('edit-message').className = 'toast-message';
    document.getElementById('edit-modal').style.display = '';
}

function closeEditModal(event) {
    if (event && event.target !== event.currentTarget) return;
    document.getElementById('edit-modal').style.display = 'none';
    editingItemId = null;
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('edit-form').addEventListener('submit', async (e) => {
        e.preventDefault();

        const itemId = document.getElementById('edit-id').value;
        const author = document.getElementById('edit-author').value.trim();
        const title = document.getElementById('edit-title').value.trim();
        const shelfName = document.getElementById('edit-shelf').value;
        const noCover = document.getElementById('edit-no-cover').checked;
        const coverLocked = document.getElementById('edit-cover-locked').checked;
        const messageEl = document.getElementById('edit-message');

        if (!author || !title) {
            showMessage(messageEl, 'Auteur en titel zijn verplicht', 'error');
            return;
        }

        try {
            const response = await fetch(`/api/wishlist/${itemId}`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ author, title, shelf_name: shelfName, no_cover: noCover, cover_locked: coverLocked }),
            });

            const data = await response.json();

            if (response.ok) {
                // Verwijder cover uit cache zodat de (eventueel nieuwe) cover opnieuw opgehaald wordt
                coverCache.delete(String(itemId));
                lastWishlistJson = null;  // forceer opnieuw tekenen
                closeEditModal();
                loadWishlist();
                loadLogs();
            } else {
                showMessage(messageEl, data.error || 'Opslaan mislukt', 'error');
            }
        } catch (error) {
            showMessage(messageEl, 'Netwerkfout: ' + error.message, 'error');
        }
    });

    // Sluit modal met Escape
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') closeEditModal();
    });
});

// ===== EIGEN COVER =====
async function sendCustomCover(body, isJson) {
    if (!editingItemId) return;
    const msg = document.getElementById('edit-message');
    showMessage(msg, 'Cover opslaan...', 'success');
    try {
        const response = await fetch(`/api/cover/${editingItemId}/custom`, {
            method: 'POST',
            headers: isJson ? { 'Content-Type': 'application/json' } : undefined,
            body,
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            showMessage(msg, data.error || 'Opslaan mislukt', 'error');
            return;
        }
        showMessage(msg, data.message || 'Cover opgeslagen', 'success');
        const lockBox = document.getElementById('edit-cover-locked');
        lockBox.checked = true;
        lockBox.disabled = false;
        lockBox.closest('label').style.opacity = '';
        document.getElementById('edit-no-cover').checked = false;
        document.getElementById('custom-cover-url').value = '';
        coverCache.delete(String(editingItemId));
        lastWishlistJson = null;
        loadWishlist();
    } catch (error) {
        showMessage(msg, 'Netwerkfout: ' + error.message, 'error');
    }
}

function uploadCoverFile(file) {
    if (!file || !file.type.startsWith('image/')) {
        showMessage(document.getElementById('edit-message'), 'Dat is geen afbeelding', 'error');
        return;
    }
    const form = new FormData();
    form.append('file', file);
    sendCustomCover(form, false);
}

function useCoverUrl() {
    const url = document.getElementById('custom-cover-url').value.trim();
    if (!url) {
        showMessage(document.getElementById('edit-message'), 'Vul eerst een link in', 'error');
        return;
    }
    sendCustomCover(JSON.stringify({ url }), true);
}

document.addEventListener('DOMContentLoaded', () => {
    const fileInput = document.getElementById('custom-cover-file');
    if (fileInput) {
        fileInput.addEventListener('change', () => {
            if (fileInput.files[0]) uploadCoverFile(fileInput.files[0]);
            fileInput.value = '';
        });
    }

    // Plakken (Cmd/Ctrl+V) van een gekopieerde afbeelding terwijl het bewerkvenster open is
    document.addEventListener('paste', (e) => {
        const modal = document.getElementById('edit-modal');
        if (!editingItemId || !modal || modal.style.display === 'none') return;
        const items = (e.clipboardData && e.clipboardData.items) || [];
        for (const it of items) {
            if (it.kind === 'file' && it.type.startsWith('image/')) {
                e.preventDefault();
                uploadCoverFile(it.getAsFile());
                return;
            }
        }
        // Geplakte tekst die een link is in het linkveld: laat de browser dat gewoon doen
    });

    // Slepen en neerzetten op het cover-vak
    const drop = document.getElementById('custom-cover-drop');
    if (drop) {
        ['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, (e) => {
            e.preventDefault(); drop.classList.add('dragover');
        }));
        ['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, (e) => {
            e.preventDefault(); drop.classList.remove('dragover');
        }));
        drop.addEventListener('drop', (e) => {
            const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
            if (file) { uploadCoverFile(file); return; }
            const url = e.dataTransfer && (e.dataTransfer.getData('text/uri-list') || e.dataTransfer.getData('text/plain'));
            if (url && /^https?:\/\//.test(url.trim())) {
                sendCustomCover(JSON.stringify({ url: url.trim() }), true);
            }
        });
    }
});

async function searchNewCover() {
    if (!editingItemId) return;
    const msg = document.getElementById('edit-message');
    showMessage(msg, 'Cover zoeken...', 'success');

    try {
        const response = await fetch(`/api/cover/${editingItemId}/refresh`, { method: 'POST' });
        const data = await response.json();

        coverCache.delete(String(editingItemId));
        lastWishlistJson = null;

        if (data.cover_url) {
            showMessage(msg, 'Nieuwe cover gevonden!', 'success');
            document.getElementById('edit-no-cover').checked = false;
            document.getElementById('edit-cover-locked').checked = false;
            document.getElementById('edit-cover-locked').disabled = false;
            document.getElementById('edit-cover-locked').closest('label').style.opacity = '';
        } else {
            showMessage(msg, 'Geen andere cover gevonden', 'error');
        }
        loadWishlist();
    } catch (error) {
        showMessage(msg, 'Fout: ' + error.message, 'error');
    }
}

// ===== UTILITY =====
function showMessage(element, message, type) {
    element.textContent = message;
    element.className = `toast-message show ${type}`;
    setTimeout(() => element.classList.remove('show'), 5000);
}

function formatDate(dateStr) {
    if (!dateStr) return '-';
    const date = new Date(dateStr);
    return date.toLocaleDateString('nl-NL', { day: '2-digit', month: 'short', year: 'numeric' });
}

function formatDateTime(dateStr) {
    if (!dateStr) return '-';
    const date = new Date(dateStr);
    return date.toLocaleString('nl-NL', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text || '';
    return div.innerHTML;
}
