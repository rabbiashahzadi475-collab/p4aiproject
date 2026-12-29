#!/usr/bin/env python
"""
SkillGap AI - Resume Keyword & Skill Gap Analyzer

Web mode:       python resume-analyzer.py          -> http://127.0.0.1:8000/
Terminal mode:  python resume-analyzer.py --cli    -> asks questions in the terminal

Accepts: PDF, DOC, DOCX, TXT, MD, and images (PNG, JPG, JPEG, BMP, TIFF, WEBP, GIF)

API:
  GET  /api/templates/   role templates for the dropdown
  POST /api/analyze/     fields: resume (file) or resume_text, job_description or
                         job_file (file), role
"""
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import asdict, dataclass, field
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd

from django.conf import settings

BASE_DIR = Path(__file__).resolve().parent
MAX_UPLOAD_BYTES = 12 * 1024 * 1024  # 12 MB, as shown in the frontend

settings.configure(
    DEBUG=True,
    SECRET_KEY="dev-only-change-me",
    ALLOWED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
    ROOT_URLCONF=__name__,
    MIDDLEWARE=[],
    INSTALLED_APPS=[],
    DATA_UPLOAD_MAX_MEMORY_SIZE=MAX_UPLOAD_BYTES + 1024 * 1024,
)

from django.http import Http404, HttpResponse, JsonResponse  # noqa: E402
from django.urls import path  # noqa: E402
from django.views.decorators.csrf import csrf_exempt  # noqa: E402
from django.views.decorators.http import require_GET, require_POST  # noqa: E402


# ===========================================================================
# Feature 1: File handling (PDF, DOC, DOCX, TXT, images)
# ===========================================================================
class ResumeFileError(Exception):
    """Raised for unsupported, oversized, empty or unreadable files."""


TEXT_EXTENSIONS = (".txt", ".md")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".gif")
SUPPORTED_EXTENSIONS = (".pdf", ".doc", ".docx") + TEXT_EXTENSIONS + IMAGE_EXTENSIONS

TESSERACT_WINDOWS = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
SOFFICE_WINDOWS = (
    Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
    Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
)


def _find_tesseract():
    found = shutil.which("tesseract")
    if found:
        return found
    return str(TESSERACT_WINDOWS) if TESSERACT_WINDOWS.exists() else None


def _find_soffice():
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for candidate in SOFFICE_WINDOWS:
        if candidate.exists():
            return str(candidate)
    return None


class FileHandler:
    def __init__(self, max_bytes: int = MAX_UPLOAD_BYTES):
        self.max_bytes = max_bytes

    def extract_text(self, filename: str, raw: bytes) -> str:
        extension = Path(filename or "").suffix.lower()
        if extension not in SUPPORTED_EXTENSIONS:
            shown = extension or "this file"
            raise ResumeFileError(
                f"{shown} is not supported. Use PDF, DOC, DOCX, TXT or an image "
                "(PNG, JPG, BMP, TIFF, WEBP)."
            )
        if not raw:
            raise ResumeFileError("The file is empty.")
        if len(raw) > self.max_bytes:
            raise ResumeFileError("The file must be 12 MB or smaller.")

        if extension == ".pdf":
            text = self._from_pdf(raw)
        elif extension == ".docx":
            text = self._from_docx(raw)
        elif extension == ".doc":
            text = self._from_doc(raw)
        elif extension in IMAGE_EXTENSIONS:
            text = self._from_image(raw)
        else:
            text = self._decode_text(raw)

        text = text.strip()
        if not text:
            raise ResumeFileError(
                "No readable text was found in this file. Scanned PDFs need to be saved "
                "as images (PNG or JPG) so OCR can read them."
            )
        return text

    @staticmethod
    def _decode_text(raw: bytes) -> str:
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return raw.decode("latin-1")

    @staticmethod
    def _from_pdf(raw: bytes) -> str:
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise ResumeFileError("PDF support needs: pip install pypdf") from exc
        try:
            reader = PdfReader(BytesIO(raw))
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception as exc:
            raise ResumeFileError("The PDF could not be read.") from exc

    @staticmethod
    def _from_docx(raw: bytes) -> str:
        try:
            import docx
        except ImportError as exc:
            raise ResumeFileError("DOCX support needs: pip install python-docx") from exc
        try:
            document = docx.Document(BytesIO(raw))
            parts = [p.text for p in document.paragraphs]
            for table in document.tables:
                for row in table.rows:
                    parts.extend(cell.text for cell in row.cells)
            return "\n".join(parts)
        except Exception as exc:
            raise ResumeFileError("The Word file could not be read.") from exc

    @classmethod
    def _from_doc(cls, raw: bytes) -> str:
        """Old .doc format: converted to .docx with LibreOffice (free), then read."""
        soffice = _find_soffice()
        if soffice is None:
            raise ResumeFileError(
                "Old .doc files need LibreOffice (free) to convert them. Install it from "
                "libreoffice.org, or save the file as .docx in Word and upload that."
            )
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "resume.doc"
            source.write_bytes(raw)
            try:
                subprocess.run(
                    [soffice, "--headless", "--convert-to", "docx", "--outdir", folder, str(source)],
                    check=True, capture_output=True, timeout=120,
                )
            except (subprocess.SubprocessError, OSError) as exc:
                raise ResumeFileError("The .doc file could not be converted to .docx.") from exc
            converted = Path(folder) / "resume.docx"
            if not converted.exists():
                raise ResumeFileError("The .doc file could not be converted to .docx.")
            return cls._from_docx(converted.read_bytes())

    @staticmethod
    def _from_image(raw: bytes) -> str:
        try:
            import pytesseract
            from PIL import Image
        except ImportError as exc:
            raise ResumeFileError("Image support needs: pip install pillow pytesseract") from exc

        tesseract = _find_tesseract()
        if tesseract is None:
            raise ResumeFileError(
                "Tesseract OCR is not installed. Install it from "
                "https://github.com/UB-Mannheim/tesseract/wiki to read images."
            )
        pytesseract.pytesseract.tesseract_cmd = tesseract
        try:
            image = Image.open(BytesIO(raw))
            return pytesseract.image_to_string(image)
        except pytesseract.TesseractNotFoundError as exc:
            raise ResumeFileError("Tesseract OCR could not be started.") from exc
        except Exception as exc:
            raise ResumeFileError("The image could not be read.") from exc


# ===========================================================================
# Feature 3 (knowledge base): rule-based skill catalog
# ===========================================================================
@dataclass(frozen=True)
class Skill:
    name: str
    category: str
    aliases: tuple = ()


DEFAULT_SKILLS = (
    # Programming languages
    Skill("Python", "Programming Languages"),
    Skill("Java", "Programming Languages"),
    Skill("C++", "Programming Languages", ("cpp",)),
    Skill("C#", "Programming Languages", ("csharp", "c sharp")),
    Skill("JavaScript", "Programming Languages", ("js",)),
    Skill("TypeScript", "Programming Languages"),
    Skill("SQL", "Programming Languages", ("structured query language",)),
    Skill("HTML", "Programming Languages", ("html5",)),
    Skill("CSS", "Programming Languages", ("css3",)),
    Skill("Data Structures & Algorithms", "Programming Languages",
          ("data structures", "algorithms", "dsa")),

    # Data & AI
    Skill("Machine Learning", "Data & AI", ("ml",)),
    Skill("Deep Learning", "Data & AI", ("neural networks",)),
    Skill("Natural Language Processing", "Data & AI", ("nlp",)),
    Skill("Computer Vision", "Data & AI"),
    Skill("Artificial Intelligence", "Data & AI", ("ai",)),
    Skill("Data Analysis", "Data & AI", ("data analytics", "data analyst")),
    Skill("Pandas", "Data & AI"),
    Skill("NumPy", "Data & AI"),
    Skill("Scikit-learn", "Data & AI", ("sklearn", "scikit learn")),
    Skill("TensorFlow", "Data & AI"),
    Skill("PyTorch", "Data & AI", ("torch",)),
    Skill("Statistics", "Data & AI", ("statistical analysis",)),
    Skill("Data Visualization", "Data & AI", ("matplotlib", "seaborn", "data visualisation")),
    Skill("Power BI", "Data & AI", ("powerbi",)),
    Skill("Tableau", "Data & AI"),
    Skill("Excel", "Data & AI", ("microsoft excel", "spreadsheets")),
    Skill("Jupyter", "Data & AI", ("jupyter notebook", "jupyter notebooks")),

    # Web & backend
    Skill("Django", "Web & Backend"),
    Skill("Flask", "Web & Backend"),
    Skill("REST APIs", "Web & Backend", ("rest api", "restful", "api development")),
    Skill("React", "Web & Backend", ("react.js", "reactjs")),
    Skill("Node.js", "Web & Backend", ("nodejs", "node")),
    Skill("Streamlit", "Web & Backend"),
    Skill("Responsive Design", "Web & Backend", ("responsive web design",)),

    # Databases
    Skill("MySQL", "Databases"),
    Skill("PostgreSQL", "Databases", ("postgres",)),
    Skill("MongoDB", "Databases", ("mongo",)),

    # Tools & platforms
    Skill("Git", "Tools & Platforms", ("github", "version control")),
    Skill("Docker", "Tools & Platforms"),
    Skill("Linux", "Tools & Platforms"),
    Skill("AWS", "Tools & Platforms", ("amazon web services",)),
    Skill("Agile", "Tools & Platforms", ("scrum",)),

    # Soft skills
    Skill("Communication", "Soft Skills", ("communication skills",)),
    Skill("Teamwork", "Soft Skills", ("team collaboration", "collaboration")),
    Skill("Problem Solving", "Soft Skills", ("problem-solving",)),
    Skill("Leadership", "Soft Skills"),
    Skill("Project Management", "Soft Skills"),
    Skill("Time Management", "Soft Skills"),
)


class SkillCatalog:
    """Detects skills with word-boundary-safe regular expressions."""

    def __init__(self, skills=DEFAULT_SKILLS):
        self._skills = {s.name: s for s in skills}
        self._alias_map = {}
        for skill in self._skills.values():
            for alias in (skill.name.lower(), *skill.aliases):
                self._alias_map[alias.lower()] = skill.name
        # Longest aliases first so "javascript" beats "java" and "node.js" beats "node".
        alternatives = "|".join(
            re.escape(alias) for alias in sorted(self._alias_map, key=len, reverse=True)
        )
        self._pattern = re.compile(rf"(?<![a-z0-9])(?:{alternatives})(?![a-z0-9])")

    def find(self, text: str) -> set:
        haystack = " " + " ".join(text.lower().split()) + " "
        return {self._alias_map[m.group(0)] for m in self._pattern.finditer(haystack)}

    def single_word_aliases(self) -> dict:
        return {a: n for a, n in self._alias_map.items() if " " not in a}

    def category_of(self, name: str) -> str:
        skill = self._skills.get(name)
        return skill.category if skill else "General"


# ===========================================================================
# Feature 2: Preprocessing with Pandas and NumPy
# ===========================================================================
STOPWORDS = frozenset("""
a an and are as at be by for from has have in is it its of on or that the this to was
were will with you your we our they their i he she him her them who which what when where
how not but if into about experience experiences years year work working team strong ability
skills skill knowledge understanding looking role candidate including etc good excellent must
plus preferred required requirements responsibilities job position company new using use time
successful familiarity related degree ideal join build develop
""".split())

_URL_OR_EMAIL = re.compile(r"https?://\S+|www\.\S+|\S+@\S+")
_NOISE = re.compile(r"[^a-z0-9+#.\- ]+")  # keeps c++, c#, node.js, problem-solving
_SPACES = re.compile(r"\s+")


class TextPreprocessor:
    def clean(self, text: str) -> str:
        text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
        text = _URL_OR_EMAIL.sub(" ", text.lower())
        text = _NOISE.sub(" ", text)
        return _SPACES.sub(" ", text).strip()

    def tokenize(self, text: str) -> list:
        tokens = (token.strip(".-") for token in self.clean(text).split())
        return [t for t in tokens if len(t) > 1 and t not in STOPWORDS and not t.isdigit()]

    def word_count(self, text: str) -> int:
        return len(self.clean(text).split())

    def token_frame(self, text: str) -> pd.DataFrame:
        """Terms and their frequencies, most frequent first (Pandas)."""
        tokens = self.tokenize(text)
        if not tokens:
            return pd.DataFrame(columns=["term", "count"])
        counts = pd.Series(tokens).value_counts()
        frame = pd.DataFrame({"term": counts.index, "count": counts.values})
        return frame.sort_values(["count", "term"], ascending=[False, True], ignore_index=True)


# ===========================================================================
# Feature 3: Skill and keyword extraction (with typo-tolerant search)
# ===========================================================================
class KeywordExtractor:
    def __init__(self, catalog, preprocessor, top_n=12, fuzzy_cutoff=0.88):
        self.catalog = catalog
        self.preprocessor = preprocessor
        self.top_n = top_n
        self.fuzzy_cutoff = fuzzy_cutoff

    def skills_in_job(self, job_description: str) -> set:
        return self.catalog.find(job_description)

    def skills_in_resume(self, resume_text: str) -> set:
        exact = self.catalog.find(resume_text)
        tokens = set(self.preprocessor.tokenize(resume_text))
        return exact | self._fuzzy_matches(tokens, exact)

    def job_keywords(self, job_description: str) -> list:
        frame = self.preprocessor.token_frame(job_description)
        return frame.head(self.top_n)["term"].tolist()

    def _fuzzy_matches(self, tokens: set, already_found: set) -> set:
        """Heuristic search: 'pythn' still counts as 'Python'."""
        found = set()
        for alias, skill in self.catalog.single_word_aliases().items():
            if len(alias) < 5 or skill in already_found or skill in found:
                continue  # short words such as 'git' cause false positives
            if difflib.get_close_matches(alias, tokens, n=1, cutoff=self.fuzzy_cutoff):
                found.add(skill)
        return found


# ===========================================================================
# Feature 4: AI-based matching (TF-IDF + cosine similarity, implemented with NumPy)
# ===========================================================================
class SimilarityMatcher:
    def similarity(self, resume_clean: str, job_clean: str) -> float:
        if not resume_clean or not job_clean:
            return 0.0
        docs = [self._terms(resume_clean), self._terms(job_clean)]
        vocab = sorted(set(docs[0]) | set(docs[1]))
        if not vocab:
            return 0.0
        index = {term: i for i, term in enumerate(vocab)}

        counts = np.zeros((2, len(vocab)))
        for row, terms in enumerate(docs):
            for term in terms:
                counts[row, index[term]] += 1

        tf = np.where(counts > 0, 1.0 + np.log(np.maximum(counts, 1)), 0.0)
        df = (counts > 0).sum(axis=0)
        idf = np.log((1 + 2) / (1 + df)) + 1.0
        vectors = tf * idf

        norms = np.linalg.norm(vectors, axis=1)
        if np.any(norms == 0):
            return 0.0
        return float(vectors[0] @ vectors[1] / (norms[0] * norms[1]))

    @staticmethod
    def _terms(text: str) -> list:
        words = [w for w in text.split() if w not in STOPWORDS and len(w) > 1]
        bigrams = [f"{a} {b}" for a, b in zip(words, words[1:])]
        return words + bigrams


# ===========================================================================
# Feature 5: Skill gap detection
# ===========================================================================
def _percent(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


@dataclass
class GapReport:
    required_skills: list = field(default_factory=list)
    matched_skills: list = field(default_factory=list)
    missing_skills: list = field(default_factory=list)
    skill_coverage: float = 0.0
    missing_keywords: list = field(default_factory=list)
    keyword_coverage: float = 0.0


class SkillGapDetector:
    def detect(self, required_skills, resume_skills, job_keywords, resume_tokens) -> GapReport:
        required = sorted(required_skills)
        matched = [s for s in required if s in resume_skills]
        missing = [s for s in required if s not in resume_skills]
        missing_keywords = [k for k in job_keywords if k not in resume_tokens]
        keyword_hits = len(job_keywords) - len(missing_keywords)
        return GapReport(
            required_skills=required,
            matched_skills=matched,
            missing_skills=missing,
            skill_coverage=_percent(len(matched), len(required)),
            missing_keywords=missing_keywords,
            keyword_coverage=_percent(keyword_hits, len(job_keywords)),
        )


# ===========================================================================
# Feature 6: Matching score (NumPy weighted average)
# ===========================================================================
class MatchingScorer:
    WEIGHTS = (0.5, 0.3, 0.2)            # skill coverage, similarity, keyword overlap
    WEIGHTS_NO_SKILLS = (0.0, 0.6, 0.4)  # used when the job names no catalog skills

    def _weights(self, has_required: bool):
        return self.WEIGHTS if has_required else self.WEIGHTS_NO_SKILLS

    def score(self, skill_coverage, similarity, keyword_coverage, has_required) -> float:
        values = np.array([skill_coverage, similarity, keyword_coverage], dtype=float)
        weights = np.array(self._weights(has_required), dtype=float)
        blended = np.average(values, weights=weights)
        return round(float(np.clip(blended, 0.0, 100.0)), 1)

    @staticmethod
    def strength_label(score: float) -> str:
        if score >= 75:
            return "Strong match"
        if score >= 50:
            return "Moderate match"
        return "Needs work"

    def explain(self, score, skill_coverage, similarity, keyword_coverage, has_required) -> str:
        w = self._weights(has_required)
        parts = []
        if has_required:
            parts.append(f"skill coverage {skill_coverage:.1f}% (weight {w[0]:.0%})")
        parts.append(f"text similarity {similarity:.1f}% (weight {w[1]:.0%})")
        parts.append(f"keyword overlap {keyword_coverage:.1f}% (weight {w[2]:.0%})")
        label = self.strength_label(score).lower()
        return f"Overall match is {score}% ({label}), a weighted blend of " + ", ".join(parts) + "."


# ===========================================================================
# Feature 7: Personalized recommendations
# ===========================================================================
CATEGORY_TIPS = {
    "Programming Languages": "Build a small project in {skill} and list it under Projects.",
    "Data & AI": "Add a hands-on {skill} project (for example, a notebook on a real dataset) and report the results.",
    "Web & Backend": "Create a portfolio app using {skill} and link the code on GitHub.",
    "Databases": "Practice {skill} with real schemas and queries, then mention it in your Skills section.",
    "Tools & Platforms": "Complete a short course or lab on {skill} and add the certificate to your resume.",
    "Soft Skills": "Show {skill} through a concrete example in your experience section, such as a team project.",
}
DEFAULT_TIP = "Demonstrate {skill} through a project or certification and list it in your Skills section."


class RecommendationEngine:
    MAX_SKILL_TIPS = 6

    def recommend(self, missing_skills, missing_keywords, similarity, word_count, category_of):
        tips = []
        for skill in missing_skills[: self.MAX_SKILL_TIPS]:
            tips.append(CATEGORY_TIPS.get(category_of(skill), DEFAULT_TIP).format(skill=skill))
        if missing_keywords:
            tips.append("Naturally include these job keywords where they truthfully apply: "
                        + ", ".join(missing_keywords[:8]) + ".")
        if similarity < 30:
            tips.append("Your wording differs noticeably from the job description. Mirror the "
                        "role's terminology in your summary and experience bullets.")
        if word_count < 150:
            tips.append("The resume is short. Add project details, responsibilities and outcomes.")
        if not missing_skills:
            tips.append("Your skills cover the job requirements well. Put the most relevant "
                        "skills and projects first.")
        tips.append("Quantify achievements with numbers such as percentages, counts or time saved.")
        return tips


# ===========================================================================
# Role templates for the frontend dropdown
# ===========================================================================
TEMPLATES = {
    "Data Analyst": (
        "We are hiring a Data Analyst to turn business data into insights. Required: strong "
        "Python and SQL skills, pandas and NumPy for data cleaning, Excel, Power BI or Tableau "
        "for dashboards, statistics, data visualization, and clear communication. Git is a plus."
    ),
    "ML Engineer": (
        "Machine Learning Engineer. Required: Python, machine learning, deep learning with "
        "TensorFlow or PyTorch, scikit-learn, NumPy, pandas, SQL, Docker for deployment, Git, "
        "REST APIs and Linux. Strong problem solving and teamwork."
    ),
    "Web Developer": (
        "Web Developer. Required: HTML, CSS, JavaScript, React, REST APIs, Django or Flask, "
        "a SQL database such as PostgreSQL or MySQL, Git and responsive design. Node.js is a "
        "plus. Strong communication and teamwork skills."
    ),
    "AI Intern": (
        "AI Intern. Required: Python, machine learning fundamentals, NumPy, pandas, data "
        "analysis, natural language processing and Git. Familiarity with scikit-learn and "
        "Jupyter notebooks is a plus. Good communication, problem solving and a willingness to learn."
    ),
}


# ===========================================================================
# Orchestrator: combines every feature into one analysis
# ===========================================================================
@dataclass
class AnalysisResult:
    role: str
    match_score: float
    strength: str
    skill_coverage: float
    text_similarity: float
    keyword_coverage: float
    score_explanation: str
    required_skills: list
    matched_skills: list
    missing_skills: list
    keywords: list
    missing_keywords: list
    resume_skills: list
    category_breakdown: list
    recommendations: list
    resume_word_count: int

    def to_dict(self) -> dict:
        return asdict(self)


class ResumeAnalyzer:
    def __init__(self, top_keywords=12):
        self.catalog = SkillCatalog()
        self.preprocessor = TextPreprocessor()
        self.extractor = KeywordExtractor(self.catalog, self.preprocessor, top_keywords)
        self.matcher = SimilarityMatcher()
        self.detector = SkillGapDetector()
        self.scorer = MatchingScorer()
        self.recommender = RecommendationEngine()

    def analyze(self, resume_text, job_description, role="Custom role") -> AnalysisResult:
        if not resume_text or not resume_text.strip():
            raise ValueError("The resume contains no readable text.")
        if not job_description or not job_description.strip():
            raise ValueError("The job description is empty.")

        required = self.extractor.skills_in_job(job_description)            # Feature 3
        resume_skills = self.extractor.skills_in_resume(resume_text)
        keywords = self.extractor.job_keywords(job_description)
        resume_tokens = set(self.preprocessor.tokenize(resume_text))

        gap = self.detector.detect(required, resume_skills, keywords, resume_tokens)  # Feature 5

        similarity = self.matcher.similarity(                                # Feature 4
            self.preprocessor.clean(resume_text),
            self.preprocessor.clean(job_description),
        ) * 100

        has_required = bool(required)                                        # Feature 6
        score = self.scorer.score(gap.skill_coverage, similarity, gap.keyword_coverage, has_required)
        explanation = self.scorer.explain(
            score, gap.skill_coverage, similarity, gap.keyword_coverage, has_required
        )

        tips = self.recommender.recommend(                                   # Feature 7
            gap.missing_skills, gap.missing_keywords, similarity,
            self.preprocessor.word_count(resume_text), self.catalog.category_of,
        )

        return AnalysisResult(
            role=role,
            match_score=score,
            strength=self.scorer.strength_label(score),
            skill_coverage=gap.skill_coverage,
            text_similarity=round(similarity, 1),
            keyword_coverage=gap.keyword_coverage,
            score_explanation=explanation,
            required_skills=gap.required_skills,
            matched_skills=gap.matched_skills,
            missing_skills=gap.missing_skills,
            keywords=keywords,
            missing_keywords=gap.missing_keywords,
            resume_skills=sorted(resume_skills),
            category_breakdown=self._category_breakdown(required, set(gap.matched_skills)),
            recommendations=tips,
            resume_word_count=self.preprocessor.word_count(resume_text),
        )

    def _category_breakdown(self, required, matched) -> list:
        rows = {}
        for skill in required:
            category = self.catalog.category_of(skill)
            row = rows.setdefault(category, {"category": category, "required": 0, "matched": 0})
            row["required"] += 1
            row["matched"] += skill in matched
        for row in rows.values():
            row["percent"] = _percent(row["matched"], row["required"])
        return sorted(rows.values(), key=lambda r: (-r["required"], r["category"]))


ANALYZER = ResumeAnalyzer()  # built once, reused by every request


# ===========================================================================
# Feature 8: Web interface and API (serves your frontend files)
# ===========================================================================
FRONTEND_FILES = {
    "index.html": "text/html; charset=utf-8",
    "theme.css": "text/css; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
}


def serve_frontend(request, filename="index.html"):
    content_type = FRONTEND_FILES.get(filename)
    if content_type is None:
        raise Http404("Not found.")
    file_path = BASE_DIR / filename
    if not file_path.is_file():
        raise Http404(f"{filename} was not found next to resume-analyzer.py.")
    return HttpResponse(file_path.read_bytes(), content_type=content_type)


@require_GET
def templates_api(request):
    return JsonResponse({"templates": TEMPLATES})


@csrf_exempt  # the frontend sends no CSRF token (local demo app)
@require_POST
def analyze_api(request):
    role = (request.POST.get("role") or "").strip()
    job_text = (request.POST.get("job_description") or "").strip()
    resume_text = (request.POST.get("resume_text") or "").strip()
    handler = FileHandler()
    try:
        resume_upload = request.FILES.get("resume")
        if resume_upload is not None:
            resume_text = handler.extract_text(resume_upload.name, resume_upload.read())
        job_upload = request.FILES.get("job_file")
        if job_upload is not None:
            job_text = handler.extract_text(job_upload.name, job_upload.read())
        if not resume_text:
            raise ResumeFileError("Upload a file or paste your resume text.")
        if not job_text and role in TEMPLATES:
            job_text = TEMPLATES[role]
        if not job_text:
            raise ValueError("Paste a job description or choose a role template.")
        result = ANALYZER.analyze(resume_text, job_text, role or "Custom role")
    except (ResumeFileError, ValueError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(result.to_dict())


urlpatterns = [
    path("api/templates/", templates_api, name="templates"),
    path("api/analyze/", analyze_api, name="analyze"),
    path("", serve_frontend, {"filename": "index.html"}, name="index"),
    path("<str:filename>", serve_frontend, name="frontend_file"),
]


# ===========================================================================
# Terminal mode: python resume-analyzer.py --cli
# ===========================================================================
def _section(title: str) -> None:
    print("\n" + "-" * 64)
    print(title)
    print("-" * 64)


def _resolve_path(typed: str):
    """Finds the file as typed, or inside the project folder."""
    cleaned = typed.strip().strip('"').strip("'")
    for candidate in (Path(cleaned), BASE_DIR / cleaned):
        if candidate.is_file():
            return candidate
    return None


def _load_file(label: str):
    """Asks for a file path until a readable file is given. Returns its text."""
    print(f"  Supported: {', '.join(SUPPORTED_EXTENSIONS)}")
    print("  Tip: drag the file into this window to fill in its path.")
    while True:
        typed = input(f"  {label} file path: ").strip()
        path = _resolve_path(typed)
        if path is None:
            print("  File not found. Check the name or path and try again.")
            continue
        try:
            text = FileHandler().extract_text(path.name, path.read_bytes())
            print(f"  Read '{path.name}' successfully.")
            return text
        except ResumeFileError as exc:
            print(f"  Error: {exc}")


def _paste_block() -> str:
    print("  Paste the text now. Press Enter on an empty line when finished:")
    lines = []
    while True:
        line = input()
        if not line.strip():
            if lines:
                return "\n".join(lines)
            continue
        lines.append(line)


def _read_resume() -> str:
    print("  Choose how to give your resume:")
    print("    1. Load a file (PDF, DOC, DOCX, TXT or image)")
    print("    2. Paste the text")
    if input("  Choose 1 or 2: ").strip() == "2":
        return _paste_block()
    return _load_file("Resume")


def _read_job() -> tuple:
    print("  Choose how to give the job description:")
    print("    1. Paste it here")
    print("    2. Load a file (PDF, DOC, DOCX, TXT or image)")
    print("    3. Use a role template")
    choice = input("  Choose 1, 2 or 3: ").strip()

    if choice == "3":
        names = list(TEMPLATES)
        for number, name in enumerate(names, start=1):
            print(f"    {number}. {name}")
        picked = input("  Template number: ").strip()
        if picked.isdigit() and 1 <= int(picked) <= len(names):
            name = names[int(picked) - 1]
            return name, TEMPLATES[name]
        print("  Invalid choice.")
        return "Custom role", ""
    if choice == "2":
        return "Custom role", _load_file("Job description")
    return "Custom role", _paste_block()


def run_terminal_mode() -> None:
    print("=" * 64)
    print(" SKILLGAP AI - RESUME KEYWORD & SKILL GAP ANALYZER (TERMINAL MODE)")
    print("=" * 64)

    _section("STEP 1 - Load the resume (Feature 1: file handling)")
    resume_text = _read_resume()
    print(f"  Loaded {len(resume_text.split()):,} words.")

    _section("STEP 2 - Load the job description")
    role, job_text = _read_job()
    if not job_text.strip():
        print("  No job description entered. Exiting.")
        return
    print(f"  Received {len(job_text.split()):,} words. Role: {role}")

    _section("STEP 3 - Clean the text (Feature 2: Pandas and NumPy)")
    print("  Resume (first 200 characters after cleaning):")
    print("   ", ANALYZER.preprocessor.clean(resume_text)[:200])
    print("  Job description (first 200 characters after cleaning):")
    print("   ", ANALYZER.preprocessor.clean(job_text)[:200])

    _section("STEP 4 - Extract skills (Feature 3)")
    required = ANALYZER.extractor.skills_in_job(job_text)
    resume_skills = ANALYZER.extractor.skills_in_resume(resume_text)
    print("  Skills the job asks for:", ", ".join(sorted(required)) or "None detected")
    print("  Skills found in your resume:", ", ".join(sorted(resume_skills)) or "None detected")

    _section("STEP 5 - Important job keywords (Pandas word frequency)")
    print("  ", ", ".join(ANALYZER.extractor.job_keywords(job_text)) or "None detected")

    result = ANALYZER.analyze(resume_text, job_text, role)

    _section("STEP 6 - Similarity (Feature 4: TF-IDF and cosine, NumPy)")
    print(f"  Text similarity: {result.text_similarity}%")

    _section("STEP 7 - Skill gap detection (Feature 5)")
    print(f"  Matched ({len(result.matched_skills)}):", ", ".join(result.matched_skills) or "None")
    print(f"  Missing ({len(result.missing_skills)}):", ", ".join(result.missing_skills) or "None")
    print(f"  Skill coverage: {result.skill_coverage}%")
    print("  Category breakdown:")
    for row in result.category_breakdown:
        print(f"    {row['category']}: {row['matched']}/{row['required']} ({row['percent']}%)")

    _section("STEP 8 - Matching score (Feature 6)")
    print(f"  Match score: {result.match_score}%  ->  {result.strength}")
    print(f"  {result.score_explanation}")

    _section("STEP 9 - Recommendations (Feature 7)")
    for number, tip in enumerate(result.recommendations, start=1):
        print(f"  {number}. {tip}")

    _section("DONE")
    if input("Save the full report as report.json? (y/n): ").strip().lower() == "y":
        Path("report.json").write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
        print("  Saved to report.json in your project folder.")


# ===========================================================================
# Entry point
# ===========================================================================
if __name__ == "__main__":
    if "--cli" in sys.argv:
        try:
            run_terminal_mode()
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled.")
        sys.exit(0)

    from django.core.management import execute_from_command_line

    print("Starting SkillGap AI at http://127.0.0.1:8000/  (Ctrl+C to stop)")
    execute_from_command_line([sys.argv[0], "runserver", "127.0.0.1:8000", "--noreload"])