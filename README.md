# Omarchy Canary

![Yellow canary with a radar dish](preview.png)

Click the canary icon to open the panel. The first open checks the free official feeds available for your country. Use **Check now** to refresh the feeds and run the local connection check if enabled. Select **Enable alerts** beside a feed to opt in. The first successful check of each feed establishes a quiet baseline.

**Affected now** appears at the top of the main panel when a favourite or alert-enabled service has a current incident. It shows the provider’s incident title, affected components when reported, and the time of the last successful check. The rest of the panel shows favourites first and always includes alert-enabled services, even after changing country. Enable **Show all services on main panel** to include the country directory.

Expand **Resolved recently · 24h** to see up to 12 recoveries from favourites and alert-enabled services. Canary shows the provider’s resolution time when it is available. Otherwise it shows when Canary first observed a known incident recover.

**Settings** has background checks, a local reachability check, quiet hours from 10 pm to 8 am, and a one-hour pause. The main panel shows when alerts are paused or quiet hours are active. Background checks and reachability start off. Background mode runs within the bar, checks every five minutes, and backs off on source errors. The local check tries HTTPS endpoints run by Google and Cloudflare and shows whether this PC can reach the internet.

Select **Check for updates** in Settings to compare your installed version with the latest stable release on GitHub. When a newer version is available, **View release** opens its release page. Canary checks for updates only when asked and installation is manual.

With **Show all services on main panel** off, background checks focus on favourites and alert-enabled feeds. Opening the panel or using **Check now** can refresh the full built-in directory. You can star services and change alert choices while a feed check is running. If alerts are enabled and background checks are off, the panel offers **Turn on background checks** so alerts can run while the panel is closed.

If every feed in a check fails, the panel says so. Reopening the panel can retry a failed batch after one minute, even if its feeds are still waiting to retry.

Desktop alerts include the incident title and affected components when reported. Use **Open status page** on an Omarchy notification to visit the provider. Choose **Send test alert** in Settings to try a sample, even with no alert subscriptions or while Canary alerts are paused.

## Find and add services

Open **Add a service**, then select the country button. The picker opens with countries that have local providers. Search by name or code across all countries, or select **Browse all countries**. Canary includes local providers in 23 countries: Australia, Brazil, Canada, France, Germany, India, Indonesia, Ireland, Italy, Japan, Mexico, the Netherlands, New Zealand, the Philippines, Poland, South Africa, South Korea, Spain, Sweden, Switzerland, Türkiye, the UK and the US. Global feeds and custom favourites are available for every country. Canary stores your selection on this device. Some providers link to their own alert setup. Consumer reports open in your browser.

Search recognises aliases such as **Charter** for Spectrum and **Comcast** for Xfinity. Directory labels help you tell **Canary alerts**, **Provider outage checker** and other link types apart.

Use the category picker to browse gaming, banking, payments, shopping and delivery, internet and mobile, power and utilities, and apps and cloud. Epic Games has Canary alerts, as do Cash App in the US and Swish in Sweden. Steam opens a third-party status dashboard. Microsoft Teams opens Microsoft’s public service health page. Banking, payment and shopping support links open the provider’s own page in the browser.

If your provider is missing, choose **Add my own service**, enter a name, and paste the provider’s public status page or outage checker. Canary checks compatible HTTPS Atlassian Statuspage URLs for a public incident history. Paste the status page’s main URL or its public API URL. When the feed validates, **Enable alerts** turns on Canary notifications using the first check as a quiet baseline. Enable **Background checks** for alerts while the panel is closed. If Canary cannot read a supported feed, the service is saved as a favourite with a browser shortcut. To retry feed detection later, add the same address again. Custom services and alert preferences are stored locally.

To delete a custom service, choose **Remove** on its row and confirm. This also clears its Canary alert choice and saved incident history. Use the star to unpin a service and keep it in the directory.

Most alert choices are whole provider feeds. Grok Bot is filtered to its labelled notices. AWS and Azure show the latest public notice. If only notice feeds are selected and they are fresh, the bird stays neutral and the tooltip says **Public notices checked**. Service health and recovery require an incident feed. Statuspage maintenance entries are excluded from incident alerts. A recovery notification requires an explicit resolution. A missing incident stays in the last known state until a successful check still omits it at least 24 hours after the first successful check that omitted it. The panel then labels it **No longer listed by provider** without sending a recovery alert. Feed failures retain cached incidents, and the panel marks older data as unknown. A purple canary means current status is unavailable. A purple dot means cached incidents need confirmation. When a successful check omits a previous incident, the tooltip names the service awaiting confirmation. Only feeds selected for alerts affect the bar indicator. Hover over the bird to see services with current incidents or unavailable status.

Local data lives in `$XDG_STATE_HOME/omarchy-service-outages` or `~/.local/state/omarchy-service-outages`. The only desktop dependencies beyond Omarchy are Python 3 and `notify-send`.

## Install on Omarchy

```sh
omarchy plugin add https://github.com/shaggyrs6-netizen/omarchy-canary --enable
```

Click the canary in the bar. Choose **Add a service** to pick a country and star your providers. Enable **Background checks** in Settings if you want Canary to check while the panel is closed. For desktop notifications, switch on alerts beside the official feeds you want to follow.

For an existing Git-managed installation, run `omarchy plugin update shaggyrs6.service-outages`. If the open panel still shows the previous controls after updating, run `omarchy restart shell`. Existing favourites and settings carry over.

To disable the widget, run `omarchy plugin disable shaggyrs6.service-outages`.

## Screenshots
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

To contribute a provider directory entry, add its country code, service name and public outage URL to `LINKS` in `outages.py`. Add the service ID to the relevant category when it belongs outside internet and mobile. Add alternate names to `SEARCH_ALIASES` where they help people find the provider. Use `LINK_LABELS` when the provider link needs a more specific label. Run the catalogue integrity test, verify that the provider page opens, and check that its entry appears with the right country selected. Thanks to [@tolixx](https://github.com/tolixx) for the [Netherlands directory](https://github.com/shaggyrs6-netizen/omarchy-canary/pull/1).

## Running tests

Run `python3 -B -m unittest discover -s tests`. Fixtures cover incident parsing,
alert transitions, cached status, slow and failed feeds, and state writes without
contacting public feeds. Failed public checks appear in the Omarchy shell log
with the feed ID and error type. The log does not include response bodies.
