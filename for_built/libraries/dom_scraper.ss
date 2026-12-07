// dom_scraper.ss — Page fetching & tag/pattern extraction (playwright / beautifulsoup4 style)
class PageExtractor[source_url, self] {
    define _loadout_ {
        self.url = source_url;
        self.html = "";
    };

    define fetch[self] {
        self.html = [terminal.command[f"curl -fsSL \"f(self.url)\"" | return_output: True]];
        return[self.html];
    };

    define extract_between[self, start_tag, end_tag] {
        return[terminal.command[f"python3 -c 'import sys, re; pat = re.escape(sys.argv[2]) + r\"(.*?)\" + re.escape(sys.argv[3]); m = re.search(pat, sys.argv[1], re.S); print(m.group(1).strip() if m else \"\")' 'f(self.html)' 'f(start_tag)' 'f(end_tag)'" | return_output: True]];
    };
};
