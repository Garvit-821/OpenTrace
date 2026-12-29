import { t } from "../i18n";
import { GitHubIcon, StarIcon } from "./Icons";

export const GITHUB_REPO_URL = "https://github.com/Garvit-821/OpenTrace";

interface GitHubStarLinkProps {
  variant?: "topbar" | "auth";
}

export function GitHubStarLink({ variant = "topbar" }: GitHubStarLinkProps) {
  return (
    <a
      className={variant === "auth" ? "auth-star-link" : "github-star-link"}
      href={GITHUB_REPO_URL}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={t("nav.starRepoAria")}
    >
      <GitHubIcon size={variant === "auth" ? 14 : 15} />
      <StarIcon size={13} className="github-star-glyph" />
      <span className="github-star-full">{t("nav.starRepo")}</span>
      {variant === "topbar" ? <span className="github-star-short">{t("nav.starShort")}</span> : null}
    </a>
  );
}
