import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { Link } from "react-router";
import { listProjects, type ProjectOut } from "../api/client";
import { t } from "../i18n";

interface ProjectPickerProps {
  projectId: string;
  onChange: (projectId: string) => void;
}

export function ProjectPicker({ projectId, onChange }: ProjectPickerProps) {
  const projectsQuery = useQuery({
    queryKey: ["projects", "picker"],
    queryFn: () => listProjects({ limit: 100 }),
  });

  const items: ProjectOut[] = projectsQuery.data?.items ?? [];

  useEffect(() => {
    if (!projectId && items[0]) {
      onChange(items[0].id);
    }
  }, [items, onChange, projectId]);

  if (projectsQuery.isPending) {
    return <div className="skeleton skeleton-line" style={{ width: 220, height: 34 }} />;
  }

  if (items.length === 0) {
    return (
      <div className="surface-card studio-empty-row">
        <span>{t("picker.noProjects")}</span>
        <Link className="btn btn-primary btn-sm" to="/projects">
          {t("picker.goProjects")}
        </Link>
      </div>
    );
  }

  return (
    <label className="studio-picker">
      <span className="studio-picker-label">{t("picker.label")}</span>
      <select
        className="field-input studio-select"
        value={projectId}
        onChange={(e) => onChange(e.target.value)}
      >
        {items.map((proj) => (
          <option key={proj.id} value={proj.id}>
            {proj.name} ({proj.slug})
          </option>
        ))}
      </select>
    </label>
  );
}
