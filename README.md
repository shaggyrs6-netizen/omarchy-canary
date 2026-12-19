# Omarchy Canary

![Yellow canary with a radar dish](preview.png)

Click the canary icon to open the panel. The first open checks the free official feeds available for your country. Use **Check now** to refresh the feeds and run the local connection check if enabled. Select **Enable alerts** beside a feed to opt in. The first successful check of each feed establishes a quiet baseline.

The main panel leads with a verdict that combines your connection state and the latest status of favourite or alert-enabled feeds. **Affected now** appears below it when a favourite or alert-enabled service has a current incident. It shows the provider’s incident title, affected components when reported, and the time of the last successful check. If its feed fails or goes stale, the incident stays near the top under **Last known incidents**, with its last reported time and the reason Canary cannot confirm it. Check times are relative, with exact timestamps on hover. The rest of the panel shows favourites first and always includes alert-enabled services, even after changing country. Enable **Show all services on main panel** to include the country directory.

With **Extra connection check** enabled, the verdict can name a DNS, routing or secure connection (TLS) failure when both check servers fail at the same stage. Mixed results and timeouts leave reachability unverified. A successful feed or check confirms reachability.

When NetworkManager reports no internet, **Regional outage reports** links to Cloudflare Radar and Georgia Tech IODA for the country selected in Canary. **Other / global** uses the worldwide dashboards. The pages can help you look for a wider disruption from a phone on mobile data. Canary opens a site only when you select its link.

**Upcoming maintenance** shows the next published window for your favourite and alert-enabled services with compatible Statuspage feeds. **Show more maintenance** opens the rest of the list when there are several scheduled windows. Times follow your desktop locale and time zone. Canary checks schedules about every 30 minutes when background checks are enabled, or when you select **Check now**. A missing schedule endpoint is skipped for a day. Planned work leaves desktop alerts and the bird untouched.

Expand **Resolved recently · 24h** to see up to 12 recoveries from favourites and alert-enabled services. Canary shows the provider’s resolution time when it is available. Otherwise it shows when Canary first observed a known incident recover.

**Settings** uses switches for background checks, the extra connection check, quiet hours and whether the main panel shows all services. Use the action buttons to pause alerts, send a test alert, preview the bird or check for updates. The main panel shows when a pause or quiet hours end. Select **Resume** there to end a pause early. Quiet hours still follow their own schedule. Background checks and reachability start off. Background mode runs within the bar, checks every five minutes, and backs off on source errors. It pauses checks while NetworkManager reports no internet or a sign-in portal, then checks again shortly after full connectivity returns. Individual feed retry delays still apply. The local check tries HTTPS endpoints run by Google and Cloudflare and shows whether this PC can reach the internet.

Select **Check for updates** in Settings to compare your installed version with the latest stable release on GitHub. When a newer version is available, **View release** opens its release page. Canary checks for updates only when asked and installation is manual.

Set **Quiet hours** in Settings using local 24-hour times. The default is 22:00 to 08:00. Daytime schedules also work. Turn on **Send a digest after quiet hours** for one summary of incident starts and explicit recoveries seen during the quiet window. A manual pause delays delivery until a check before the next quiet window.

## Internet health

Open **Health** and enable **Record connection history** to start a local log. With background checks enabled, Canary observes NetworkManager changes even when the panel is closed. Otherwise recording is limited to time in the panel. Enable **Connection and recovery alerts** separately to receive desktop updates. Global pauses and quiet hours apply.

Choose **7 days** or **30 days**. Observed time excludes unknown connectivity, long sampling gaps, shell restarts and detected sleep. The figures estimate interruptions seen from this PC. A captive portal, limited access or a failed DNS check can interrupt access without establishing the cause. The panel lists the latest 30 affected intervals. Export CSV writes the full selected window with local timestamps, offsets and durations in seconds. Up to 4,000 intervals are retained locally. With the extra check enabled, matching probe failures help explain simultaneous feed failures.

## Personal monitors

Open **Monitors** and enter a name and one address. **Save and check** starts a manual check. Background checks run about every five minutes when enabled. Each monitor has its own alert switch, initially off. A successful check establishes a baseline. Two consecutive failed checks can trigger an alert, followed by one recovery when the target responds again. Use **Remove** twice to stop and forget a monitor.

- **Website** checks a public HTTPS address on port 443. Use the final URL without credentials, queries or fragments. Canary checks response headers, keeps certificate verification on and follows no redirects. A redirect is inconclusive. A failure describes what this PC observed.
- **Device** sends one ping to a private IPv4 address you specify. Devices can block ping. The same address may refer to different hardware on another network. Remove the monitor before changing networks if needed.

Personal targets and connection history stay on this PC and are excluded from portable settings. The bird continues to represent subscribed service feeds. Use the Monitors page for personal results.

## Personalise Canary

- Use a feed’s **⋯** menu to refresh it individually, copy incident details or pause that service’s alerts for 15 minutes, one hour or four hours. Checks and the bird continue while alerts are paused. Use the same menu to resume early.
- **Groups** suggests activities when two or more favourites or subscriptions match. Review the selection and name before saving.

- **Groups** lets you organise favourites and subscriptions around activities such as work or gaming. Choose **New group**, name it, select services and save. A service can belong to several groups. The panel names groups affected by current incidents and desktop alerts include group names. Adding a member keeps its existing alert choice. Manual links can be opened from the group.
- In **Add a service**, filter by **Automatic alerts** or **Manual links**. In **Add my own service**, enter the website and choose **Find a status feed**. Canary uses known addresses or checks a public HTTPS Statuspage endpoint under the site's status subdomain. Review the suggested address, choose **Use this address**, then save. Subscriptions are opt-in.
- Use **⋯ → Incident history** on an incident feed for up to 100 dated entries from the local cache over 30 days. Times depend on the provider and when Canary was running. Duration uses provider timestamps when both are available. Previously cached events may lack observation times.
- **⋯ → Scan on phone** generates a QR code locally with `qrencode`. Offline, the panel also offers a regional report code and **Network settings**. Use mobile data on the phone.
- **Settings → Export or import settings** creates a new private JSON file in the chosen folder. To restore, paste its local path, preview the selection and choose **Apply imported settings**. This replaces preferences and groups, keeps existing custom services and leaves incident history on this device. Exported URLs and group names may be personal.

The portable file uses UTF-8 JSON with `format` set to `canary-settings`, `version` set to 1 and a `settings` object. Service IDs identify favourites, alerts, group members and component filters. Quiet times are minutes after local midnight. See `portable.py` for the field definitions and validation. Windows Canary needs an importer for this format.

With **Show all services on main panel** off, background checks focus on favourites and alert-enabled feeds. Opening the panel or using **Check now** can refresh the full built-in directory. You can star services and change alert choices while a feed check is running. If alerts are enabled and background checks are off, the panel offers **Turn on background checks** so alerts can run while the panel is closed.

If every feed in a check fails, the panel says so. Reopening the panel can retry a failed batch after one minute, even if its feeds are still waiting to retry.

Canary uses conditional requests for incident and notice feeds that provide an ETag or Last-Modified header. When a provider confirms the feed is unchanged, Canary reuses the cached results and updates the check time without repeating alerts. Feeds without these headers are downloaded as usual.

Desktop alerts include the incident title and affected components when reported. Use **Open status page** on an Omarchy notification to visit the provider. Choose **Send test alert** in Settings to try a sample, even with no alert subscriptions or while Canary alerts are paused.

## Find and add services

Open **Add a service**, then select the country button. The picker opens with countries that have local providers. Search by name or code across all countries, or select **Browse all countries**. Canary includes local providers in 23 countries: Australia, Brazil, Canada, France, Germany, India, Indonesia, Ireland, Italy, Japan, Mexico, the Netherlands, New Zealand, the Philippines, Poland, South Africa, South Korea, Spain, Sweden, Switzerland, Türkiye, the UK and the US. Global feeds and custom favourites are available for every country. Canary stores your selection on this device. Some providers link to their own alert setup. Consumer reports open in your browser.

Search recognises aliases such as **Charter** for Spectrum and **Comcast** for Xfinity. Directory labels help you tell **Canary alerts**, **Provider outage checker** and other link types apart.

Use the category picker to browse gaming, banking, payments, shopping and delivery, internet and mobile, power and utilities, and apps and cloud. Epic Games has Canary alerts, as do Cash App in the US and Swish in Sweden. Steam opens a third-party status dashboard. Microsoft Teams opens Microsoft’s public service health page. Banking, payment and shopping support links open the provider’s own page in the browser.

If your provider is missing, choose **Add my own service**. Pick a suggested feed to fill in the name and address, or enter them yourself. Select **Save to favourites** to check the address. Canary checks compatible HTTPS Atlassian Statuspage URLs for a public incident history. Paste the status page’s main URL or its public API URL. When the feed validates, **Enable alerts** turns on Canary notifications using the first check as a quiet baseline. Enable **Background checks** for alerts while the panel is closed. If Canary cannot read a supported feed, the service is saved as a favourite with a browser shortcut. To retry feed detection later, add the same address again. Custom services and alert preferences are stored locally.

Buttons marked **↗** open the named destination in your browser. To delete a custom service, open **⋯** on its row, choose **Remove**, and confirm. This also clears its Canary alert choice and saved incident history. Use the star to unpin a service and keep it in the directory.

On a compatible Statuspage service, open **⋯ → Alert components** to choose which parts of the service can send notifications. For example, select **Actions** on GitHub and save the filter. Choose **Use all components** and save to restore service-wide alerts. Incidents without component information still qualify for alerts. The filter applies to desktop notifications, so the bird and panel continue to show all service incidents.

Most alert choices are whole provider feeds. Grok Bot is filtered to its labelled notices. AWS and Azure show the latest public notice. If only notice feeds are selected and they are fresh, the bird stays neutral and the tooltip says **Public notices checked**. Service health and recovery require an incident feed. Statuspage maintenance entries are excluded from incident alerts. A recovery notification requires an explicit resolution. A missing incident stays in the last known state until a successful check still omits it at least 24 hours after the first successful check that omitted it. The panel then labels it **No longer listed by provider** without sending a recovery alert. Feed failures retain cached incidents, and the panel marks older data as unknown. A question-mark badge means current status is unavailable, and a hollow ring means cached incidents need confirmation. The bird is outlined when neutral. Affected services get a count badge, or one or two marks on small bars for one or multiple services. The tooltip gives the exact count. When a successful check omits a previous incident, the tooltip names the service awaiting confirmation. The bar badge counts affected services with alerts enabled. The panel also shows affected favourites with alerts off and labels them on their cards. The hover tooltip explains the difference and names services with current incidents or unavailable status. Open **Bird status key** on the main panel for examples of each symbol.

Incident notifications put the service and change in the title, with up to two short lines below. Escalations and explicit recoveries update the original notification when it is still available. Three or more new updates in the same check are grouped. Recovery and test notifications use low urgency.

Local data lives in `$XDG_STATE_HOME/omarchy-service-outages` or `~/.local/state/omarchy-service-outages`. Canary uses Python 3, `notify-send` and NetworkManager. QR codes require `qrencode`, incident copying uses `wl-copy` and device monitoring uses `ping`.

## Install on Omarchy

```sh
omarchy plugin add https://github.com/shaggyrs6-netizen/omarchy-canary --enable
```

Click the canary in the bar. Choose **Add a service** to pick a country and star your providers. Enable **Background checks** in Settings if you want Canary to check while the panel is closed. For desktop notifications, switch on alerts beside the official feeds you want to follow.

For an existing Git-managed installation, run `omarchy plugin update shaggyrs6.service-outages`. If the open panel still shows the previous controls after updating, run `omarchy restart shell`. Existing favourites and settings carry over.

To disable the widget, run `omarchy plugin disable shaggyrs6.service-outages`.

## Screenshots

### v0.7.0 · Internet health and personal monitoring

These Quickshell examples use sample incidents, connection history and device addresses.

| Internet health | Personal monitors |
| --- | --- |
| ![Observed interruptions and export](screenshots/v0.7.0/health.png) | ![Website and local device checks](screenshots/v0.7.0/monitors.png) |

[Main panel](screenshots/v0.7.0/favourites.png) · [DNS diagnosis](screenshots/v0.7.0/diagnosis.png) · [Website setup](screenshots/v0.7.0/website.png) · [Device setup](screenshots/v0.7.0/device.png) · [Service pauses](screenshots/v0.7.0/pause-feed.png) · [Suggested groups](screenshots/v0.7.0/groups.png)

### Earlier features

The following v0.5.1 examples use sample incidents and settings.

| An incident affecting Development | Personal impact groups |
| --- | --- |
| ![Service verdict and affected group](screenshots/v0.5.1/favourites.png) | ![Development and Gaming groups](screenshots/v0.5.1/groups.png) |

[Group editor](screenshots/v0.5.1/edit-group.png) · [Incident history](screenshots/v0.5.1/history.png) · [Coverage](screenshots/v0.5.1/directory.png) · [Feed discovery](screenshots/v0.5.1/custom.png) · [QR code](screenshots/v0.5.1/qr.png) · [Quiet hours](screenshots/v0.5.1/settings.png) · [Settings import](screenshots/v0.5.1/transfer.png)

| Connection verdict and last known incidents | Component alert filters |
| --- | --- |
| ![Current GitHub incident and last known Slack incident with check times](screenshots/v0.4.4/connection-verdict.png) | ![GitHub Actions selected in the alert components picker](screenshots/v0.4.4/component-alerts.png) |

![Morning digest with the yellow radar canary](screenshots/v0.4.4/morning-digest.png)

| Recent recoveries (sample incidents) | Gaming directory |
| --- | --- |
| ![Resolved recently shows incidents that closed in the past 24 hours](screenshots/v0.3.0/resolved-recently.png) | ![Gaming category with Epic Games, Steam and other platforms](screenshots/v0.3.0/gaming.png) |

![Affected now with example GitHub and Discord incidents](screenshots/affected-now.png)

![Live Canary test notification showing a sample incident and the Open status page button](screenshots/incident-test-notification.png)

| Provider alias search | Netherlands directory |
| --- | --- |
| ![Searching for Comcast finds the Xfinity outage checker](screenshots/provider-search-comcast.png) | ![Dutch broadband, mobile, power and gas outage links](screenshots/netherlands-directory.png) |

![Bar tooltip listing Claude as the affected service](screenshots/affected-services-tooltip.png)

| Country picker | Add a custom service |
| --- | --- |
| ![Searchable country picker showing countries with local providers](screenshots/v0.4.2/countries-with-local-providers.png) | ![Add my own service form with name and public URL](screenshots/add-custom-service.png) |

| Favourites and alert controls | Test alert in Settings |
| --- | --- |
| ![Custom feed and outage checker with Remove and explicit alert controls](screenshots/custom-services-and-alerts.png) | ![Settings showing the Send test alert button](screenshots/test-alert-setting.png) |

![Green, amber and red bar icons captured in the colour preview](screenshots/bar-colours.png)

## Licence

[MIT](LICENSE)


## Contributing provider entries

To contribute a provider directory entry, add its country code, service name and public outage URL to `LINKS` in `catalogue.json`. Add the service ID to the relevant category when it belongs outside internet and mobile. Add alternate names to `SEARCH_ALIASES` where they help people find the provider. Use `LINK_LABELS` when the provider link needs a more specific label. Run the catalogue integrity test, verify that the provider page opens, and check that its entry appears with the right country selected. Thanks to [@tolixx](https://github.com/tolixx) for the [Netherlands directory](https://github.com/shaggyrs6-netizen/omarchy-canary/pull/1).

## Running tests

Run `python3 -B -m unittest discover -s tests`. Fixtures cover incident parsing,
alert transitions, cached status, slow and failed feeds, and state writes without
contacting public feeds. Failed public checks appear in the Omarchy shell log
with the feed ID and error type. The log does not include response bodies.

## Link and feed health checks

Run `python3 -B check_health.py links` with Lychee on your PATH, or pass
`--lychee /path/to/lychee`. This checks the README and public catalogue
links, including provider alert signup pages. Run `python3 -B check_health.py
feeds` to download and parse each built-in and suggested feed using Canary’s
normal parser. Both commands work independently of your installed plugin and
its saved state.

The GitHub Actions workflow runs on Mondays and can be started manually.
It reports broken links and feed failures in one issue, updating the existing
open issue on subsequent runs. Redirects, access blocks, timeouts and other
inconclusive link checks appear in the run summary for manual review.
