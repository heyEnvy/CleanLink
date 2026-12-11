use std::collections::{HashMap, HashSet};

/// Removed from any site.
const GLOBAL_PARAMS: &[&str] = &[
    "fbclid",
    "gclid",
    "gclsrc",
    "dclid",
    "gbraid",
    "wbraid",
    "msclkid",
    "yclid",
    "twclid",
    "ttclid",
    "li_fat_id",
    "mc_cid",
    "mc_eid",
    "igshid",
    "igsh",
    "_hsenc",
    "_hsmi",
    "mkt_tok",
    "oly_anon_id",
    "oly_enc_id",
    "rb_clickid",
    "s_cid",
    "vero_id",
    "vero_conv",
    "wickedid",
    "__s",
    "_gl",
    "srsltid",
];
const GLOBAL_PREFIXES: &[&str] = &["utm_", "pk_", "mtm_", "hsa_"];

/// Removed only on these sites, because the same name means something real elsewhere
/// (for example "t" is a timestamp on YouTube but a tracker on X).
/// Affiliate/creator tags like Amazon's "tag" are deliberately never removed.
const SITE_PARAMS: &[(&str, &[&str])] = &[
    ("youtube.com", &["si", "feature", "pp"]),
    ("youtu.be", &["si", "feature"]),
    ("spotify.com", &["si", "context", "nd", "dlsi"]),
    ("twitter.com", &["s", "t", "ref_src", "ref_url"]),
    ("x.com", &["s", "t", "ref_src", "ref_url"]),
    ("instagram.com", &["img_index"]),
    (
        "tiktok.com",
        &[
            "is_from_webapp",
            "sender_device",
            "sender_web_id",
            "_r",
            "_t",
            "share_app_id",
            "share_link_id",
            "social_sharing",
            "web_id",
        ],
    ),
    ("reddit.com", &["share_id", "rdt", "ref", "ref_source"]),
    ("facebook.com", &["mibextid", "rdid", "share_url"]),
    ("linkedin.com", &["trk", "trackingId", "lipi", "rcm"]),
    (
        "amazon",
        &[
            "ref",
            "ref_",
            "pd_rd_w",
            "pd_rd_wg",
            "pd_rd_r",
            "pd_rd_i",
            "pf_rd_p",
            "pf_rd_r",
            "pf_rd_s",
            "pf_rd_t",
            "pf_rd_i",
            "pf_rd_m",
            "content-id",
            "crid",
            "sprefix",
            "qid",
            "sr",
            "dib",
            "dib_tag",
        ],
    ),
];

const AMAZON_TLDS: &[&str] = &[
    "com", "ca", "de", "fr", "it", "es", "nl", "se", "pl", "in", "sg", "ae", "sa", "eg", "co.uk", "co.jp", "com.au",
    "com.br", "com.mx", "com.tr", "com.be",
];

/// A user list: params that apply everywhere plus params that apply to one site.
#[derive(Default)]
pub struct Rules {
    everywhere: HashSet<String>,
    sites: HashMap<String, HashSet<String>>,
}

impl Rules {
    /// One rule per line: "param" for every site, or "site.com param" for one site. # = comment.
    pub fn parse(text: &str) -> Rules {
        let mut rules = Rules::default();
        for line in text.split(['\n', '\r']) {
            let parts: Vec<&str> = line.split('#').next().unwrap_or_default().split_whitespace().collect();
            match parts[..] {
                [param] => {
                    rules.everywhere.insert(param.to_string());
                }
                [site, param] => {
                    rules.sites.entry(site.to_lowercase()).or_default().insert(param.to_string());
                }
                _ => {}
            }
        }
        rules
    }

    fn has(&self, host: &str, key: &str) -> bool {
        self.everywhere.contains(key) || self.sites.iter().any(|(site, keys)| on_site(host, site) && keys.contains(key))
    }
}

/// The site itself or one of its subdomains.
fn on_site(host: &str, site: &str) -> bool {
    host.strip_suffix(site).is_some_and(|rest| rest.is_empty() || rest.ends_with('.'))
}

fn is_amazon(host: &str) -> bool {
    AMAZON_TLDS.iter().any(|tld| host.strip_suffix(tld).is_some_and(|rest| on_site(rest, "amazon.")))
}

fn builtin_has(host: &str, key: &str) -> bool {
    SITE_PARAMS.iter().any(|(site, keys)| {
        (if *site == "amazon" { is_amazon(host) } else { on_site(host, site) }) && keys.contains(&key)
    })
}

/// http:// or https:// followed by anything without spaces.
fn is_url(s: &str) -> bool {
    ["https://", "http://"].iter().any(|scheme| {
        s.get(..scheme.len()).is_some_and(|start| start.eq_ignore_ascii_case(scheme))
            && s.len() > scheme.len()
            && !s.contains(char::is_whitespace)
    })
}

/// The url with tracking parameters removed. Anything unknown is kept.
/// `remove` is the inclusive list; `keep` is the exclusive list and wins over everything.
pub fn clean_url(url: &str, remove: &Rules, keep: &Rules) -> String {
    if !is_url(url) {
        return url.to_string();
    }
    let (rest, fragment) = url.split_once('#').map_or((url, None), |(r, f)| (r, Some(f)));
    let (mut base, query) = rest.split_once('?').unwrap_or((rest, ""));
    let authority = base.split_once("://").map_or("", |(_, r)| r).split('/').next().unwrap_or_default();
    let host = authority.rsplit('@').next().unwrap_or_default().split(':').next().unwrap_or_default().to_lowercase();
    let tracking = |key: &str| {
        !keep.has(&host, key)
            && (GLOBAL_PARAMS.contains(&key)
                || GLOBAL_PREFIXES.iter().any(|p| key.to_lowercase().starts_with(p))
                || builtin_has(&host, key)
                || remove.has(&host, key))
    };

    // Amazon also puts tracking in the path: /dp/B0XXXX/ref=sr_1_1
    if is_amazon(&host)
        && !keep.has(&host, "ref")
        && let Some(i) = base.rfind('/').filter(|&i| base[i + 1..].starts_with("ref="))
    {
        base = &base[..i];
    }

    let kept: Vec<&str> =
        query.split('&').filter(|p| !p.is_empty() && !tracking(p.split('=').next().unwrap_or_default())).collect();
    let mut out = base.to_string();
    if !kept.is_empty() {
        out += "?";
        out += &kept.join("&");
    }
    if let Some(fragment) = fragment {
        out += "#";
        out += fragment;
    }
    out
}

/// The cleaned link when the text is exactly one link (surrounding spaces allowed) with something to remove.
pub fn clean_text(text: &str, remove: &Rules, keep: &Rules) -> Option<String> {
    let link = text.trim();
    let cleaned = clean_url(link, remove, keep);
    (cleaned != link).then_some(cleaned)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn check(dirty: &str, clean: &str) {
        assert_eq!(clean_url(dirty, &Rules::default(), &Rules::default()), clean);
    }

    #[test]
    fn utm_removed_everywhere() {
        check("https://example.com/post?utm_source=x&utm_medium=y&id=5", "https://example.com/post?id=5");
    }

    #[test]
    fn click_ids_removed() {
        check("https://example.com/?fbclid=abc", "https://example.com/");
        check("https://shop.com/item?gclid=1&color=red", "https://shop.com/item?color=red");
    }

    #[test]
    fn youtube_keeps_video_and_timestamp() {
        check(
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42&si=XYZ&feature=share",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42",
        );
        check("https://youtu.be/dQw4w9WgXcQ?si=abc", "https://youtu.be/dQw4w9WgXcQ");
    }

    #[test]
    fn site_rules_stay_on_their_site() {
        // "t" is tracking on X but must survive on other sites
        check("https://x.com/user/status/1?s=20&t=abc", "https://x.com/user/status/1");
        check("https://example.com/?t=abc&si=1", "https://example.com/?t=abc&si=1");
        check("https://notx.com/?s=1", "https://notx.com/?s=1");
    }

    #[test]
    fn amazon_keeps_creator_tag() {
        check(
            "https://www.amazon.com/dp/B0ABC/ref=sr_1_1?tag=creator-20&qid=123&sr=8-1",
            "https://www.amazon.com/dp/B0ABC?tag=creator-20",
        );
        check(
            "https://www.amazon.co.uk/dp/B0ABC?tag=creator-21&pd_rd_w=x",
            "https://www.amazon.co.uk/dp/B0ABC?tag=creator-21",
        );
        check("https://fakeamazon.com/dp/B0ABC/ref=x?qid=1", "https://fakeamazon.com/dp/B0ABC/ref=x?qid=1");
    }

    #[test]
    fn unknown_params_kept_in_order_and_encoding() {
        check("https://example.com/s?q=a%20b&page=2&utm_term=x&z", "https://example.com/s?q=a%20b&page=2&z");
    }

    #[test]
    fn fragment_kept() {
        check("https://example.com/doc?utm_source=x#section-2", "https://example.com/doc#section-2");
    }

    #[test]
    fn clean_url_unchanged() {
        check("https://example.com/a?b=c", "https://example.com/a?b=c");
    }

    #[test]
    fn host_found_past_login_and_port() {
        check("HTTPS://user@WWW.X.com:8080/i?UTM_x=1&s=2&a=1", "HTTPS://user@WWW.X.com:8080/i?a=1");
    }

    #[test]
    fn non_links_untouched() {
        for text in ["hello", "my password 123", "see https://x.com/?utm_source=a here", "", "https://"] {
            assert_eq!(clean_text(text, &Rules::default(), &Rules::default()), None);
        }
    }

    #[test]
    fn link_with_spaces_cleaned() {
        assert_eq!(
            clean_text("  https://example.com/?utm_source=a \n", &Rules::default(), &Rules::default()).as_deref(),
            Some("https://example.com/")
        );
        assert_eq!(clean_text(" https://example.com/ ", &Rules::default(), &Rules::default()), None);
    }

    #[test]
    fn parse() {
        let r = Rules::parse("# comment\r\nfoo\n\nExample.com bar  # trailing comment\n");
        assert_eq!(r.everywhere, HashSet::from(["foo".to_string()]));
        assert_eq!(r.sites, HashMap::from([("example.com".to_string(), HashSet::from(["bar".to_string()]))]));
    }

    #[test]
    fn inclusive_removes_extra() {
        let remove = Rules::parse("foo\nexample.com bar");
        let none = Rules::default();
        assert_eq!(clean_url("https://a.com/?foo=1&bar=2", &remove, &none), "https://a.com/?bar=2");
        assert_eq!(
            clean_url("https://www.example.com/?foo=1&bar=2&x=3", &remove, &none),
            "https://www.example.com/?x=3"
        );
    }

    #[test]
    fn exclusive_beats_builtin_and_inclusive() {
        let keep = Rules::parse("youtube.com si\nfoo");
        let remove = Rules::parse("foo");
        assert_eq!(
            clean_url("https://www.youtube.com/watch?v=1&si=abc&feature=share&foo=2", &remove, &keep),
            "https://www.youtube.com/watch?v=1&si=abc&foo=2"
        );
    }

    #[test]
    fn exclusive_keeps_amazon_ref_path() {
        let keep = Rules::parse("amazon.com ref");
        assert_eq!(
            clean_url("https://www.amazon.com/dp/B0ABC/ref=sr_1_1", &Rules::default(), &keep),
            "https://www.amazon.com/dp/B0ABC/ref=sr_1_1"
        );
    }
}
