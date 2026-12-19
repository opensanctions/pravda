() => {
    document.body.normalize();
    const walker = document.createTreeWalker(
        document.body, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT
    );
    const range = document.createRange();
    const segments = [];
    const options = { granularity: 'sentence' };
    let sentences;
    try {
        sentences = new Intl.Segmenter(document.documentElement.lang || undefined, options);
    } catch {
        // A malformed lang attribute isn't a valid locale.
        sentences = new Intl.Segmenter(undefined, options);
    }

    const structural = 'h1,h2,h3,h4,h5,h6,li,dt,dd,tr,pre';
    const blocks = `${structural},td,th,p,div,section,article,main,aside,nav,
        header,footer,figcaption,caption,blockquote,address,body`;
    let group, previousBox;
    let text = '', runs = [];

    function flush() {
        if (!runs.length) return;
        const parts = group.matches(structural)
            ? [{ index: 0, segment: text }]
            : sentences.segment(text);

        // Walk forward through the source runs. At a shared boundary a start
        // belongs to the next node, but an exclusive end belongs to the last.
        let cursor = 0;
        for (const { index, segment } of parts) {
            const trimmed = segment.trim();
            if (!trimmed) continue;
            const start = index + segment.length - segment.trimStart().length;
            const end = start + trimmed.length;
            while (runs[cursor + 1]?.offset <= start) cursor++;
            const first = runs[cursor];
            while (runs[cursor + 1]?.offset < end) cursor++;
            const last = runs[cursor];
            segments.push({
                text: trimmed.replace(/\s+/gu, ' '),
                start: [first.index, start - first.offset],
                end: [last.index, end - last.offset],
            });
        }
        text = '';
        runs = [];
    }

    let index = -1, lineBreak = false;
    while (walker.nextNode()) {
        const node = walker.currentNode;
        if (node.nodeType === Node.ELEMENT_NODE) {
            if (node.tagName === 'BR') lineBreak = true;
            continue;
        }
        // Count every text node, even when its content won't be emitted.
        index++;
        const parent = node.parentElement;
        if (parent.closest('script,style,noscript,template')) continue;
        // A space at a line wrap may have no rect but still separates words.
        if (node.data.trim()) {
            range.selectNodeContents(node);
            if (![...range.getClientRects()].some(r => r.width && r.height)) continue;
        }

        const box = parent.closest(blocks);
        const nextGroup = parent.closest('tr') || box;
        if (nextGroup !== group) flush();
        group = nextGroup;
        if (runs.length && (lineBreak || box !== previousBox)) text += ' ';
        previousBox = box;
        lineBreak = false;
        runs.push({ index, offset: text.length });
        // Flatten source newlines before sentence breaking. Don't collapse
        // whitespace until after mapping offsets back to the original nodes.
        text += node.data.replace(/\s/gu, ' ');
    }
    flush();
    return JSON.stringify(segments);
}
