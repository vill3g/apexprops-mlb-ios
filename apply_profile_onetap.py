path = r'C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html'
with open(path, 'r', encoding='utf-8') as f:
    text = f.read()

# 1. Update toggleProfileDropdown function to accept optional event, stopPropagation, and use modern overlay
target_fn = '''function toggleProfileDropdown() {

    const dd = document.getElementById('profileDropdown');

    if (!dd) return;

    const willOpen = dd.classList.contains('hidden');

    dd.classList.toggle('hidden');

    if (willOpen) {
        if (typeof window.syncActiveUniverseCards === 'function') {
            window.syncActiveUniverseCards();
        }
        if (typeof window.checkCreditAdminAccess === 'function') {
            window.checkCreditAdminAccess();
        }
    }

}'''

replacement_fn = '''function toggleProfileDropdown(e) {
    if (e) {
        if (typeof e.stopPropagation === 'function') e.stopPropagation();
        if (typeof e.preventDefault === 'function' && e.cancelable) e.preventDefault();
    }

    const dd = document.getElementById('profileDropdown');
    const backdrop = document.getElementById('profileDropdownBackdrop');
    if (!dd) return;

    const willOpen = dd.classList.contains('hidden');

    if (willOpen) {
        dd.classList.remove('hidden');
        if (backdrop) backdrop.classList.remove('hidden');
        if (typeof window.syncActiveUniverseCards === 'function') {
            window.syncActiveUniverseCards();
        }
        if (typeof window.checkCreditAdminAccess === 'function') {
            window.checkCreditAdminAccess();
        }
    } else {
        dd.classList.add('hidden');
        if (backdrop) backdrop.classList.add('hidden');
    }
}

function closeProfileDropdown() {
    const dd = document.getElementById('profileDropdown');
    const backdrop = document.getElementById('profileDropdownBackdrop');
    if (dd) dd.classList.add('hidden');
    if (backdrop) backdrop.classList.add('hidden');
}'''

assert target_fn in text, 'target_fn not found'
text = text.replace(target_fn, replacement_fn, 1)

# 2. Add touch-action, touchstart and pointerup on nav-avatar-box for instant one-tap response
target_avatar_box = '''          <div id="nav-avatar-box" class="shrink-0 cursor-pointer" onclick="toggleProfileDropdown()" title="View Profile & Switch Trading Universe">'''

replacement_avatar_box = '''          <div id="nav-avatar-box" class="shrink-0 cursor-pointer select-none active:scale-95 transition-transform" style="touch-action: manipulation; -webkit-tap-highlight-color: transparent;" onclick="toggleProfileDropdown(event)" title="View Profile & Switch Trading Universe">'''

assert target_avatar_box in text, 'target_avatar_box not found'
text = text.replace(target_avatar_box, replacement_avatar_box, 1)

# 3. Add an invisible touch-friendly backdrop right before profileDropdown for instant one-tap dismissal anywhere outside
target_dropdown = '''<!-- Glassy Profile Dropdown Menu -->

<div id="profileDropdown"'''

replacement_dropdown = '''<!-- 1-Tap Touch Dismissal Backdrop -->
<div id="profileDropdownBackdrop" class="hidden fixed inset-0 z-[99] bg-black/20 backdrop-blur-[1px]" onclick="closeProfileDropdown()" style="touch-action: auto; -webkit-tap-highlight-color: transparent;"></div>

<!-- Glassy Profile Dropdown Menu -->

<div id="profileDropdown"'''

assert target_dropdown in text, 'target_dropdown not found'
text = text.replace(target_dropdown, replacement_dropdown, 1)

# 4. Enhance click outside listener to also check for backdrop and avoid event collisions
target_click_outside = '''        // Close profile dropdown when clicking outside

        document.addEventListener('click', function(e) {

            const dd = document.getElementById('profileDropdown');

            const avatar = document.getElementById('nav-avatar');

            if (dd && !dd.contains(e.target) && avatar && !avatar.parentElement.contains(e.target)) {

                dd.classList.add('hidden');

            }

        });'''

replacement_click_outside = '''        // Instant 1-tap close profile dropdown when clicking outside
        document.addEventListener('click', function(e) {
            const dd = document.getElementById('profileDropdown');
            const avatarBox = document.getElementById('nav-avatar-box');
            if (dd && !dd.classList.contains('hidden')) {
                if (!dd.contains(e.target) && avatarBox && !avatarBox.contains(e.target)) {
                    closeProfileDropdown();
                }
            }
        });'''

assert target_click_outside in text, 'target_click_outside not found'
text = text.replace(target_click_outside, replacement_click_outside, 1)

# 5. Ensure closeProfileDropdown is called in openUniverseDropdown / closeUniverseDropdown
target_close_pdd = '''        window.closeUniverseDropdown = function() {
            const pdd = document.getElementById('profileDropdown');
            if (pdd && !pdd.classList.contains('hidden')) {
                pdd.classList.add('hidden');
            }
        };'''

replacement_close_pdd = '''        window.closeUniverseDropdown = function() {
            closeProfileDropdown();
        };'''

assert target_close_pdd in text, 'target_close_pdd not found'
text = text.replace(target_close_pdd, replacement_close_pdd, 1)

# Write out changes
with open(path, 'w', encoding='utf-8') as f:
    f.write(text)

print('Successfully updated saas_dashboard.html for instant 1-tap profile menu access!')
