<p align="center">
  <a href="https://changedetection.io/plugins"><img src="https://raw.githubusercontent.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/master/docs/sitemap-robots-monitor.png" alt="Sitemap monitor and robots.txt checker: a friendly robot looks after the tree of pages of a website" width="100%"></a>
</p>

<h1 align="center">Sitemap Monitor & robots.txt Checker</h1>

<p align="center">
  <b>Get a notification when pages appear, vanish or move, when something in your sitemap breaks,<br>and when robots.txt starts hiding you from Google or ChatGPT.</b>
</p>

<p align="center">
  Sitemap change notifications by <b>email, Discord, Slack, Microsoft Teams, Telegram</b> and more than 100 other services.
</p>

<p align="center">
  <a href="https://github.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/actions/workflows/test.yml"><img src="https://github.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/actions/workflows/test.yml/badge.svg?branch=master" alt="Tests"></a>
  <a href="https://pypi.org/project/changedetection.io-sitemap-robots-monitor/"><img src="https://img.shields.io/pypi/v/changedetection.io-sitemap-robots-monitor?color=7c6cf2" alt="PyPI version"></a>
  <a href="https://github.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/blob/master/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-37c596" alt="Apache-2.0 license"></a>
  <a href="https://github.com/dgtlmoon/changedetection.io"><img src="https://img.shields.io/badge/for-changedetection.io-ff5c39" alt="For changedetection.io"></a>
  <a href="https://github.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/stargazers"><img src="https://img.shields.io/github/stars/dgtlmoon/changedetection.io-sitemap-robots-monitor?color=ffb84d" alt="GitHub stars"></a>
</p>

<p align="center">
  <a href="#what-changed-and-when">What changed</a> ·
  <a href="#who-can-read-your-site">AI & search access</a> ·
  <a href="#sitemap-analyses">Analyses</a> ·
  <a href="#mcp-ask-your-ai-assistant-what-happened">MCP / AI</a> ·
  <a href="#what-you-wont-find-elsewhere">Why this one</a> ·
  <a href="#get-started">Get started</a>
</p>

---

Your sitemap is the list of every page you want the world to find. Your robots.txt decides who may read them.
Both are changed by plugins, deployments and colleagues, and **nobody gets told**. You find out weeks later, from a traffic report.

This plugin for [changedetection.io](https://changedetection.io) reads both for you, as often as you like, and tells you in plain words.

| You look after... | It tells you |
|---|---|
| **Content** | The new article is in the sitemap. The old landing page is gone. `/about` moved to `/company/about`. |
| **SEO** | 340 pages are blocked by a new robots.txt rule. A sitemap can't be read. The "last modified" dates are nonsense. |
| **Brand & AI visibility** | ChatGPT search can't read your site since Monday. Cloudflare added rules that aren't in your own file. |
| **Security** | A staging address is in the public sitemap. 400 pages appeared that nobody on your team wrote. |
| **The competition** | They opened a `/stores/` section, launched three products and quietly dropped two. |

<img src="https://raw.githubusercontent.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/master/docs/watch-list.webp" alt="Monitoring the sitemaps of several websites in one list" width="100%">

## What changed, and when

**An alert tells you once. A history answers questions.** Every change is kept. Pick any two dates and see what is different
between them: last week, or since the relaunch in spring.

<img src="https://raw.githubusercontent.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/master/docs/what-changed.webp" alt="Sitemap change history: compare the sitemap and robots.txt between any two dates" width="100%">

Below that is the list of exactly what happened, the most important first:

<img src="https://raw.githubusercontent.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/master/docs/changes.webp" alt="Report of sitemap changes: new pages, removed pages, a new section and a blocked AI crawler" width="100%">

## Notifications when your sitemap or robots.txt changes

Get **sitemap change notifications** and **robots.txt change alerts** by email, Discord, Slack, Microsoft Teams (MS Teams), Telegram, WhatsApp, SMS, a webhook
and [more than 100 other services](https://github.com/caronc/apprise/wiki), or read them as RSS. You choose what is worth an interruption:

- **Pages:** new, removed and moved pages
- **Sitemap problems:** an invalid sitemap, one that can't be read, and also the good news when it is solved
- **robots.txt changes:** a rule is added or removed, with what it means for your pages
- **Only a part of the site:** for example just `/blog/*`, or everything but `*/tag/*`

**Set it up in a few minutes,** step by step:

- [Email notifications when a web page changes](https://changedetection.io/tutorial/email-notification-when-web-page-changes-how)
- [Discord alerts](https://changedetection.io/tutorial/discord-alerts-page-content-changes) with what changed
- [Slack notifications](https://changedetection.io/tutorial/slack-notifications-when-web-page-changes-how)
- [A record of every change in Google Sheets](https://changedetection.io/tutorial/record-competitor-website-changes-google-sheets-data-studio), for charts and reports
- [AI summaries of each change](https://changedetection.io/tutorial/ai-summary-and-change-detection-bring-your-own-key), with your own key

More in the [changedetection.io tutorials](https://changedetection.io/tutorials).

And it knows when to stay quiet. Another order of the same pages is not a change. A sitemap that didn't load is not "all pages removed". When a large part
of the site seems to be gone, it looks a second time before it tells you.

## Who can read your site?

A robots.txt checker that gives an answer, not a list of rules. One table for Google, Bing and the AI assistants, with what a block really does:
blocking an AI *training* crawler is a choice, blocking its *search* crawler makes you invisible in its answers.

<img src="https://raw.githubusercontent.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/master/docs/ai-access.webp" alt="robots.txt checker that shows which search engines and AI crawlers are blocked, such as ChatGPT, Claude, Perplexity and Gemini" width="100%">

## Sitemap Analyses

Each watched site has a **Sitemap Analyses** tab, next to its history and its preview:

- **How large the site is now**, in pages and sitemap files
- **How it moved in the last 30 days:** pages added, removed and moved
- **Every page of the site in one list:** search it, or show only the new, the removed or the broken ones. With when we saw it first, when it was last modified and
  where a moved page went. When you let it check the pages, also if each one works, its HTTP status (200, 404, 500..) and how fast the server answered
- **Open problems**, and since when
- **How many versions of robots.txt** there have been

<img src="https://raw.githubusercontent.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/master/docs/analyses.webp" alt="Sitemap analysis: all URLs of a website in one list with their HTTP status, 404 errors, redirects, response time and last modified date" width="100%">

This is the beginning, more analyses are coming. They will have something to work with: from the first check, the plugin records when each page appeared,
disappeared, moved or came back. **So the sooner you start, the more there is to see.**

## MCP: ask your AI assistant what happened

changedetection.io has an [MCP server](https://changedetection.io/MCP), so Claude, ChatGPT and other assistants can work with your monitors.
This plugin adds three tools to it, for questions that normally cost an afternoon:

| Tool | What it knows |
|---|---|
| `sitemap_timeline` | Pages, robots.txt rules, AI access, problems and security warnings of a site on one timeline |
| `sitemap_lost_pages` | Every page that left, where it probably moved to, and the new pages it could redirect to |
| `sitemap_compare_sites` | What a group of sites added, removed and moved: in which sections, about which topics |

An SEO assistant can look at your sitemap as it is today. **This one remembers what it was like before.** Some things to ask:

**When something went wrong**
> *Our traffic dropped in the first week of March. What changed on the site around then?*

> *Since when can't ChatGPT search read our site, and which robots.txt rule did that?*

> *Did anything appear in our sitemap this month that looks like spam or a test page?*

**After a relaunch**
> *Which old addresses still need a redirect? Suggest the best new page for each, as a CSV file for our developer.*

> *Compare the week before and after the relaunch: which sections got smaller?*

**About the competition**
> *What did the sites in my "competitors" group publish this month, and which topics do we not write about?*

> *Who opened a new section this quarter? Who stopped publishing?*

**For the Monday meeting**
> *Summarise what changed on all our websites last week in five lines, the risky things first.*

**To set it up for you**
> *Monitor the sitemaps of these ten websites once a day and put them in the group "competitors".*

The three tools only read, they can't change anything.

## What you won't find elsewhere

| Many sitemap monitors | This one |
|---|---|
| Send an alert, then it's gone | **Keeps the history**, compare any two dates |
| "1 removed, 1 added" | **"Moved"**, with the old and the new address |
| Trust the dates in the sitemap | **Records what it saw itself**, and warns when the dates are not believable |
| "robots.txt changed" | **What it means:** "your site will not be shown in ChatGPT search answers" |
| Panic when a sitemap fails to load | **Looks again**, and keeps the pages as they were |
| Check that the XML is valid | Also looks for **staging addresses, passwords in addresses and spam pages** |
| Stop at a few thousand pages | Tested with **915,150 pages in 92 sitemaps** |
| A dashboard to click through | **Ask your AI assistant**, with tools made for it |
| Charge for each website | **Open source**, on your own server |

It can be pointed at any public website, so also at your competitors': see which sections they invest in, what they launch and what they stop doing.

<details>
<summary><b>Everything it checks</b></summary>

**Sitemaps:** sitemap indexes, XML, `.xml.gz` and text sitemaps. Files that can't be read, are empty, too large or not valid. Incomplete or duplicate addresses,
invalid or future dates, nearly all pages with the same date, `http://` pages on an `https://` site, www and non-www mixed up.

**News, images, videos and languages:** missing required parts, old articles marked as news, parts that Google no longer reads, language versions that don't point back to each other.

**robots.txt:** errors that make Google stop reading the site, an HTML page in its place, rules that do nothing, a block for one bot that by accident is for everybody, files over Google's size limit, new sitemaps,
and pages that are in the sitemap but blocked.

**Security:** staging or internal addresses, pages that look like they should be private, passwords or tokens in addresses, many pages at once in a new section,
pages in another script than before, sitemaps that suddenly are on another site.

**The pages, if you want:** open only the new and removed ones, a few others each time, or all of them once a day, to find the ones that don't work.
This is off by default, because opening many pages can get you blocked by bot protection such as Cloudflare.
Pages are opened with plain requests through the proxy of the watch, or with its Chrome browser if you prefer that.
Several pages are opened at the same time. A large site goes on by itself in batches until all pages had their turn, also when there are 50,000.
What doesn't work is reported as it is found, or in one report at the end.

</details>

## Get started

You need changedetection.io **0.71.4 or newer**. Add the plugin to `docker-compose.yml`, it is installed at the next start:

```yaml
environment:
  - EXTRA_PACKAGES=changedetection.io-sitemap-robots-monitor
```

Not using Docker? `pip install changedetection.io-sitemap-robots-monitor` in the same environment, then restart.

Then add a website, choose **Sitemap & robots.txt Monitor**, and you are done. The address of the site is enough, its sitemaps are found by themselves.
You can also give it one sitemap, or a robots.txt. When the address ends in `sitemap.xml` or `robots.txt` this monitor is chosen for you.

<img src="https://raw.githubusercontent.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/master/docs/settings.webp" alt="Settings of the sitemap monitor: which pages to watch and which changes to report" width="100%">

## Questions

**How do I get sitemap change notifications in Discord, Slack, Microsoft Teams or by email?**
Add the site as above and set up a notification in changedetection.io, one line for each service. The message has the new, removed and moved pages in it.

**How do I monitor robots.txt for changes?**
It is included with each site. To watch a site by its robots.txt, add the address of the `robots.txt`. You are told about every rule, sitemap and other line that is added or removed.

**How often does it check?**
As often as you set. Once a day is fine for most sites, an hour for a news site.

**Is a very large site a problem?**
No. A large sitemap is read in several parts, and the list says which part it is at. The limit is 2,000,000 pages, and you can change it.

**Can I ask an AI about the changes?**
Yes, see [above](#mcp-ask-your-ai-assistant-what-happened).

## More

[changedetection.io](https://changedetection.io) · [All plugins](https://changedetection.io/plugins) · [Tutorials](https://changedetection.io/tutorials) ·
[Report a problem](https://github.com/dgtlmoon/changedetection.io-sitemap-robots-monitor/issues)

<sub>Apache-2.0. Product names belong to their owners, this project is not connected to them.</sub>
