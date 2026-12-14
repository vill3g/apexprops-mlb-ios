
const fs = require('fs');
const dashboardHtml = fs.readFileSync('C:/Users/Vill3/.gemini/antigravity/brain/452da265-3211-40e4-a21f-974cbad40b0f/scratch/reconstruct_v3/saas_dashboard.html', 'utf8');

// Find the crypto floor script tag
const startTag = '<script>\n(function() {\n    \'use strict\';\n\n    let canvas = null;';
const altStart = dashboardHtml.indexOf('CRYPTO UNIVERSE ONLY: 5-Human Trading Floor Canvas Engine');
console.log('altStart:', altStart);

const scriptStart = dashboardHtml.indexOf('<script>', altStart);
const scriptEnd = dashboardHtml.indexOf('</script>', scriptStart);
const code = dashboardHtml.slice(scriptStart + 8, scriptEnd);

try {
    new Function(code);
    console.log('Dashboard crypto floor script: SYNTAX OK');
} catch (err) {
    console.error('Dashboard crypto floor script SYNTAX ERROR:', err);
}
