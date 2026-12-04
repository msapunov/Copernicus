from calendar import timegm
from datetime import datetime as dt
from datetime import timezone
from logging import debug, error
from paramiko import SSHException
from paramiko.pkey import PKey, PublicBlob
from pathlib import PurePath
from textwrap import shorten

from flask_login import UserMixin, current_user
from sqlalchemy import func
from werkzeug.security import check_password_hash, generate_password_hash

from base import db
from base.functions import full_name as fn
from base.functions import generate_password, process_register_user

__author__ = "Matvey Sapunov"
__copyright__ = "Aix Marseille University"


utc = timezone.utc


class Accounting(db.Model):
    """Records of per-user CPU consumption for a project."""

    __tablename__ = "accounting"
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    resources_id = db.Column(db.Integer, db.ForeignKey("project_resources.id"))
    resources = db.relationship("Resources", foreign_keys=resources_id)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id"))
    project = db.relationship("Project", foreign_keys=project_id)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    user = db.relationship("User", foreign_keys=user_id)
    date = db.Column(db.DateTime(True))
    cpu = db.Column(db.Integer, db.CheckConstraint("cpu>=0"))

    def __repr__(self) -> str:
        """Return a string representation of the Accounting record."""
        return f"<Account ID {self.id}>"


class ACLDB(db.Model):
    """Access control list entries defining user roles."""

    __tablename__ = "acl"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    is_user = db.Column(db.Boolean, default=True)
    is_responsible = db.Column(db.Boolean, default=False)
    is_manager = db.Column(db.Boolean, default=False)
    is_tech = db.Column(db.Boolean, default=False)
    is_committee = db.Column(db.Boolean, default=False)
    is_admin = db.Column(db.Boolean, default=False)
    modified = db.Column(db.DateTime(True))
    created = db.Column(db.DateTime(True))

    def to_dict(self) -> dict:
        """Serialize the ACL record to a dictionary.

        Returns:
            Dictionary with role booleans and timestamps.
        """
        start = self.created.strftime("%Y-%m-%d %X %Z") if self.created else ""
        mod = self.modified.strftime("%Y-%m-%d %X %Z") if self.modified else ""
        return {
            "id": self.id,
            "user": self.is_user,
            "responsible": self.is_responsible,
            "manager": self.is_manager,
            "tech": self.is_tech,
            "committee": self.is_committee,
            "admin": self.is_admin,
            "created": start,
            "modified": mod,
        }


class MethodDB(db.Model):
    """Registered HTTP endpoints with associated ACL requirements."""

    __tablename__ = "methods"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    endpoint = db.Column(db.String(512), unique=True)
    acl_id = db.Column(db.Integer, db.ForeignKey("acl.id"))
    acl = db.relationship("ACLDB", uselist=False, backref="methods")
    comment = db.Column(db.Text)
    modified = db.Column(db.DateTime(True))
    created = db.Column(db.DateTime(True))
    author_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    author = db.relationship("User", foreign_keys=author_id)


class UserProjectLink(db.Model):
    """Many-to-many association table between users and projects."""

    __tablename__ = "user_project"

    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id"),
                           primary_key=True)


class Thematic(db.Model):
    """Project thematic classification."""

    __tablename__ = "project_thematic"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    name = db.Column(db.String(256))
    description = db.Column(db.String(256))
    keywords = db.Column(db.String(256))

    def __repr__(self) -> str:
        """Return a string representation of the Thematic."""
        return f"Thematic: {self.name}"


class Project(db.Model):
    """A computing project with associated users, resources, and metadata."""

    __tablename__ = "projects"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    title = db.Column(db.String(256))
    description = db.Column(db.String)
    scientific_fields = db.Column(db.String(256))
    numerical_methods = db.Column(db.String)
    computing_resources = db.Column(db.String)
    project_management = db.Column(db.String)
    project_motivation = db.Column(db.String)
    active = db.Column(db.Boolean, default=False)
    modified = db.Column(db.DateTime(True))
    created = db.Column(db.DateTime(True))
    comment = db.Column(db.Text)
    gid = db.Column(db.Integer)
    priority = db.Column(db.Integer, default=0)
    name = db.Column(db.String(128))
    type = db.Column(db.String(1))

    thematic_id = db.Column(db.Integer, db.ForeignKey("project_thematic.id"))
    thematic = db.relationship("Thematic", foreign_keys=thematic_id, post_update=True)

    responsible_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    responsible = db.relationship("User", backref="responsible",
                                  uselist=False, foreign_keys=responsible_id)

    files = db.relationship("File", back_populates="project")
    articles = db.relationship("ArticleDB", back_populates="project")
    users = db.relationship("User", secondary="user_project",
                            back_populates="project")

    approve_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    approve = db.relationship("User", foreign_keys=approve_id)

    resources_id = db.Column(db.Integer, db.ForeignKey("project_resources.id"))
    resources = db.relationship("Resources", foreign_keys=resources_id,
                                post_update=True)

    ref_id = db.Column(db.Integer, db.ForeignKey("register.id"))
    ref = db.relationship("Register", foreign_keys=ref_id)

    def __repr__(self) -> str:
        """Return a string representation of the Project."""
        return f"<Project {self.get_name()}>"

    def account_by_user(self, daily: bool | None = None) -> dict:
        """Return CPU consumption grouped by user.

        Args:
            daily: If True, group results by day as well.

        Returns:
            Dictionary mapping user login (and optionally date) to CPU hours.
        """
        result = self.resources.consumption_by_user(daily)
        if not result:
            return {}
        if daily:
            return {i[1].strftime("%Y-%m-%d"): {i[0]: i[2]} for i in result}
        else:
            return {key: value for key, value in result}

    def account(self) -> int:
        """Return the total CPU consumption for this project.

        Returns:
            Total CPU hours consumed, or 0 if no consumption recorded.
        """
        result = self.resources.consumption()
        return result if result else 0

    def get_name(self) -> str:
        """Return the project name, generating one if not set.

        The generated name is the type followed by the zero-padded ID.

        Returns:
            Project name string.
        """
        if self.name:
            return self.name
        pid = self.id
        genre = self.type
        return f"{genre}{str(pid).zfill(3)}"

    def api_resources(self) -> dict:
        """Return a compact resource summary for API responses.

        Returns:
            Dictionary with CPU, finish/start dates, responsible contact,
            and project identification.
        """
        return {
            "cpu": self.resources.cpu,
            "finish": self.resources.ttl.strftime("%Y-%m-%d %X"),
            "start": self.resources.created.strftime("%Y-%m-%d %X"),
            "notify": self.responsible.email,
            "name": self.responsible.full_name(),
            "id": self.id,
            "project": self.get_name(),
        }

    def pretty_dict(self) -> dict:
        """Return a human-readable representation of the project.

        Includes responsible name, lab, resource CPU, and user list.

        Returns:
            Dictionary with augmented project details.
        """
        rec = self.to_dict()
        rec["approve"] = self.approve.full_name()
        rec["lab"] = self.responsible.lab
        rec["responsible"] = self.responsible.full_name()
        rec["resources"] = self.resources.cpu
        tmp = [f"{u.full_name()} <{u.email}>" for u in self.users]
        rec["users"] = tmp
        return rec

    def consumed(self) -> int:
        """Return the total CPU hours consumed.

        Returns:
            Total consumption value from resources.
        """
        return self.resources.usage()

    def consumed_use(self) -> float:
        """Return the consumption percentage as a float.

        Returns:
            Float between 0 and 100 representing usage percentage.
        """
        usage = self.resources.usage()  # with percents
        return float(usage.replace("%", "")) if usage else 0.0

    def to_dict(self) -> dict:
        """Serialize the project to a full dictionary.

        Includes metadata, resources, responsible, users, articles, files,
        consumption, and allocation dates.

        Returns:
            Dictionary with complete project information.
        """
        if self.created:
            created = self.created.strftime("%Y-%m-%d %X %Z")
        else:
            created = ""
        if self.modified:
            modified = self.modified.strftime("%Y-%m-%d %X %Z")
        else:
            modified = ""

        if self.resources.created:
            start = self.resources.created.strftime("%Y-%m-%d %X %Z")
        else:
            start = ""
        if self.resources.ttl:
            end = self.resources.ttl.strftime("%Y-%m-%d %X %Z")
        else:
            end = ""
        if self.responsible:
            responsible = self.responsible.to_dict()
            responsible_login = self.responsible.login
        else:
            responsible = ""
            responsible_login = ""
        if self.ref:
            ref = self.ref.project_id()
        else:
            ref = ""
        usage = self.resources.usage()  # with percents
        use = float(usage.replace("%", "")) if usage else 0
        result = {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "scientific_fields": self.scientific_fields,
            "thematic": self.thematic.name if self.thematic else "",
            "numerical_methods": self.numerical_methods,
            "computing_resources": self.computing_resources,
            "project_management": self.project_management,
            "project_motivation": self.project_motivation,
            "active": self.active,
            "modified": modified,
            "created": created,
            "comment": self.comment,
            "gid": self.gid,
            "priority": self.priority,
            "name": self.get_name(),
            "type": self.type,
            "responsible": responsible,
            "responsible_login": responsible_login,
            "files": list(map(lambda x: x.path, self.files)),
            "articles": list(map(lambda x: x.info, self.articles)),
            "users": list(map(lambda x: x.to_dict(), self.users)),
            "approve": self.approve.to_dict(),
            "resources": self.resources.to_dict(),
            "allocation_start": start,
            "allocation_end": end,
            "ref": ref,
            "total": self.resources.cpu if self.resources else 0,
            "consumed": self.account(),
            "consumed_use": use,
            "consumed_usage": usage,
        }
        return result


class Extend(db.Model):
    """A request to extend, renew, transform, or activate a project."""

    __tablename__ = "project_extension"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    extend = db.Column(db.Boolean)
    exception = db.Column(db.Boolean)
    reason = db.Column(db.Text)
    hours = db.Column(db.Integer, db.CheckConstraint("hours>=0"))
    created = db.Column(db.DateTime(True))
    modified = db.Column(db.DateTime(True))
    accepted = db.Column(db.Boolean)
    processed = db.Column(db.Boolean, default=False)
    decision = db.Column(db.Text)
    done = db.Column(db.Boolean, default=False)
    present_use = db.Column(db.Integer)
    present_total = db.Column(db.Integer)
    usage_percent = db.Column(db.String(10))
    activate = db.Column(db.Boolean, default=False)
    transform = db.Column(db.String(1), default="")
    ttl = db.Column(db.DateTime(True))

    doc_id = db.Column(db.Integer, db.ForeignKey("project_files.id"))
    doc = db.relationship("File", foreign_keys=[doc_id])

    project_id = db.Column(db.Integer, db.ForeignKey("projects.id"))
    project = db.relationship("Project", foreign_keys=project_id)

    approve_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    approve = db.relationship("User", foreign_keys=approve_id)

    def __repr__(self) -> str:
        """Return a string representation of the Extend record."""
        return f"<Extension for project {self.project.get_name()}>"

    def about(self) -> str:
        """Return a short description of the request type.

        Returns:
            String like ``"exceptional transformation"``, ``"extension"``,
            ``"renewal"``, or ``"activation"``.
        """
        result = ""
        if self.exception:
            result += "exceptional "
        if self.transform != " ":
            result += "transformation"
        elif self.activate:
            result += "activation"
        else:
            if self.extend:
                result += "extension"
            else:
                result += "renewal"
        return result

    def api(self) -> dict:
        """Return a compact API representation of the extension request.

        Returns:
            Dictionary with CPU, allocation dates, responsible info, and
            transformation details.
        """
        return {
            "cpu": self.hours,
            "finish": timegm(self.project.resources.ttl.utctimetuple()),  # TODO: check if needed
            "start": timegm(self.project.resources.created.utctimetuple()),
            "notify": self.project.responsible.email,
            "name": self.project.responsible.full_name(),
            "id": self.id,
            "add_hours": self.extend,
            "project": self.project.get_name(),
            "transform": self.transform,
        }

    def to_dict(self) -> dict:
        """Serialize the extension request to a full dictionary.

        Includes request metadata, decision, usage information, and project
        details.

        Returns:
            Dictionary with complete extension request information.
        """
        start = self.created.strftime("%Y-%m-%d %X %Z") if self.created else ""
        mod = self.modified.strftime("%Y-%m-%d %X %Z") if self.modified else ""
        approve = self.approve.full_name() if self.approve else ""
        usage = self.project.resources.usage().replace("%", "")  # No percents
        use = self.project.resources.consumption()
        return {
            "id": self.id,
            "extension": self.extend,
            "exception": self.exception,
            "reason": self.reason,
            "hours": self.hours,
            "created": start,
            "modified": mod,
            "accepted": self.accepted,
            "processed": self.processed,
            "decision": self.decision,
            "done": self.done,
            "activate": self.activate,
            "transform": self.transform,
            "project": self.project.id,
            "total": self.present_total,
            "initial_use": self.present_use,
            "initial_usage": self.usage_percent,
            "present_use": use,  # Should be inverse with use
            "present_usage": usage,
            "name": self.project.get_name(),
            "approve": approve,
            "responsible": self.project.responsible.full_name(),
            "responsible_login": self.project.responsible.login,
            "about": self.about(),
        }


class ArticleDB(db.Model):
    """A scientific article associated with a project."""

    __tablename__ = "project_articles"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    info = db.Column(db.Text)
    created = db.Column(db.DateTime(True), default=dt.now(utc))

    project_id = db.Column(db.Integer, db.ForeignKey("projects.id"))
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    project = db.relationship("Project", back_populates="articles")
    user = db.relationship("User", foreign_keys=user_id)


class File(db.Model):
    """A file attached to a project (e.g. activity report)."""

    __tablename__ = "project_files"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    path = db.Column(db.Text)
    size = db.Column(db.Integer)
    comment = db.Column(db.Text)
    created = db.Column(db.DateTime(True), default=dt.now(utc))

    project_id = db.Column(db.Integer, db.ForeignKey("projects.id"))
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    project = db.relationship("Project", back_populates="files")
    user = db.relationship("User", foreign_keys=user_id)

    def name(self) -> str:
        """Return the file name from the path.

        Returns:
            The base name of the file.
        """
        return PurePath(self.path).name


class Resources(db.Model):
    """Allocation resources (CPU hours, validity period) for a project."""

    __tablename__ = "project_resources"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    approve_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    approve = db.relationship("User", foreign_keys=approve_id)

    file_id = db.Column(db.Integer, db.ForeignKey("project_files.id"))
    file = db.relationship("File", foreign_keys=file_id)

    valid = db.Column(db.Boolean, default=False)
    cpu = db.Column(db.Integer, db.CheckConstraint("cpu>=0"))
    type = db.Column(db.String(1))
    comment = db.Column(db.Text)
    modified = db.Column(db.DateTime(True))
    created = db.Column(db.DateTime(True), default=dt.now(utc))
    ttl = db.Column(db.DateTime(True))
    project = db.Column(db.String)
    treated = db.Column(db.Boolean, default=False)

    def to_dict(self) -> dict:
        """Serialize the resources record to a dictionary.

        Returns:
            Dictionary with approval, file, validity, CPU, and dates.
        """
        start = self.created.strftime("%Y-%m-%d %X %Z") if self.created else ""
        mod = self.modified.strftime("%Y-%m-%d %X %Z") if self.modified else ""
        ttl = self.ttl.strftime("%Y-%m-%d %X %Z") if self.ttl else ""
        return {
            "id": self.id,
            "approve": self.approve.to_dict(),
            "report": self.file.path if self.file else False,
            "valid": self.valid,
            "cpu": self.cpu,
            "type": self.type,
            "comment": self.comment,
            "created": start,
            "modified": mod,
            "finish": ttl,
        }

    def consumption_by_user(self, daily: bool | None = None) -> list:
        """Return CPU consumption grouped by user.

        Args:
            daily: If True, also group by date.

        Returns:
            List of (user_login, [date,] total_cpu) tuples.
        """
        query = (Accounting.query.join(User, Accounting.user_id == User.id)
                 .filter(Accounting.resources_id == self.id))
        if daily:
            return query.group_by(
                User.login, Accounting.date
            ).with_entities(
                User.login, Accounting.date, func.sum(Accounting.cpu)
            ).all()
        else:
            return query.group_by(
                User.login
            ).with_entities(
                User.login, func.sum(Accounting.cpu)
            ).all()
    def consumption(self) -> int:
        """Return the total CPU consumption for this resource allocation.

        Returns:
            Total CPU hours consumed (aggregate across all users).
        """
        return (
            Accounting.query.filter_by(resources=self, user=None)
            .with_entities(func.sum(Accounting.cpu))
            .scalar()
        )

    def usage(self) -> str:
        """Calculate the usage percentage of the allocated CPU.

        Returns:
            Formatted percentage string (e.g. ``"45.2%"``) or ``"0%"`` if
            no consumption recorded.
        """
        debug(f"Calculating usage for project {self.project}")
        conso = self.consumption()
        total = self.cpu
        if not conso:
            return "0%"
        try:
            return f"{float(conso) / float(total):.1%}"
        except TypeError as err:
            error(f"Failed to calculate project usage: {err}")
            return "0%"


class User(UserMixin, db.Model):
    """A user of the system, with authentication, ACL, and project membership."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    name = db.Column(db.String(128))
    surname = db.Column(db.String(128))
    email = db.Column(db.String(128))
    phone = db.Column(db.String(10))
    lab = db.Column(db.String(128))
    position = db.Column(db.String(128))
    login = db.Column(db.String(128))
    acl_id = db.Column(db.Integer, db.ForeignKey("acl.id"))
    acl = db.relationship("ACLDB", uselist=False, backref="users")
    project = db.relationship(
        "Project", secondary="user_project", back_populates="users"
    )
    active = db.Column(db.Boolean, default=False)
    archived = db.Column(db.DateTime(True), default=None, nullable=True)
    comment = db.Column(db.Text)
    modified = db.Column(db.DateTime(True))
    created = db.Column(db.DateTime(True))
    uid = db.Column(db.Integer)
    hash = db.Column(db.String(162))
    first_login = db.Column(db.Boolean, default=True)
    seen = db.Column(db.DateTime(True))
    login_failures = db.Column(db.Integer, default=0, nullable=False)
    suspend_until = db.Column(db.DateTime(True), nullable=True, default=None)
    user_keys = db.relationship("SSHKey", back_populates="user",
        cascade="all, delete-orphan", passive_deletes=True,
    )

    def __repr__(self) -> str:
        """Return a string representation of the User."""
        return f"<User {self.login}>"

    def reset_password(self) -> str:
        """Generate a random password, hash it, and save to the database.

        Returns:
            The plain-text password (to be communicated to the user).
        """
        password = generate_password()
        self.hash = generate_password_hash(password)
        self.first_login = True
        db.session.commit()
        return password

    def set_password(self, password: str) -> str:
        """Hash and store a new password, marking first_login as False.

        Args:
            password: The new plain-text password.

        Returns:
            The plain-text password for confirmation.
        """
        self.hash = generate_password_hash(password)
        self.first_login = False
        db.session.commit()
        return password

    def check_password(self, password: str) -> bool:
        """Verify a password against the stored hash.

        If the stored hash uses the PBKDF2-SHA256 algorithm and verification
        succeeds, the hash is re-upgraded in place without changing any
        other user attributes (such as ``first_login``).

        Args:
            password: The plain-text password to check.

        Returns:
            True if the password matches, False otherwise.
        """
        result = check_password_hash(self.hash, password)
        if result and "pbkdf2:sha256" in self.hash:
            self.hash = generate_password_hash(password)
            db.session.commit()
        return result

    def full(self) -> str:
        """Return a full human-readable identifier for the user.

        Format: ``Full Name <email> [login]``

        Returns:
            Formatted user string.
        """
        return f"{self.full_name()} <{self.email}> [{self.login}]"

    def full_name(self) -> str:
        """Return the user's capitalized full name.

        Returns:
            Properly capitalized full name.
        """
        return fn(self.name, self.surname)

    def permissions(self) -> list:
        """Return a list of permission strings based on the user's ACL.

        Returns:
            List containing any of: ``user``, ``responsible``, ``manager``,
            ``tech``, ``committee``, ``admin``.
        """
        perm = []
        if self.acl.is_user:
            perm.append("user")
        if self.acl.is_responsible:
            perm.append("responsible")
        if self.acl.is_manager:
            perm.append("manager")
        if self.acl.is_tech:
            perm.append("tech")
        if self.acl.is_committee:
            perm.append("committee")
        if self.acl.is_admin:
            perm.append("admin")
        return perm

    def project_names(self) -> list:
        """Return a list of project names this user belongs to.

        Returns:
            List of project name strings.
        """
        projects = list(self.project)
        names = map(lambda x: x.get_name(), projects)
        return list(names)

    def project_ids(self) -> list:
        """Return a list of project IDs this user belongs to.

        Returns:
            List of project integer IDs.
        """
        projects = list(self.project)
        ids = map(lambda x: x.id, projects)
        return list(ids)

    def details(self) -> dict:
        """Return detailed user information including ACL, projects, and status.

        Returns:
            Dictionary with all user fields, ACL roles, project names, and
            password status.
        """
        if self.acl.created:
            start = self.acl.created.strftime("%Y-%m-%d %X %Z")
        else:
            start = ""
        if self.acl.modified:
            mod = self.acl.modified.strftime("%Y-%m-%d %X %Z")
        else:
            mod = ""
        if self.archived:
            archived = self.archived.strftime("%Y-%m-%d %X %Z")
        else:
            archived = ""
        return {
            "id": self.id,
            "login": self.login,
            "name": self.name,
            "fullname": self.full_name(),
            "surname": self.surname,
            "email": self.email,
            "phone": self.phone,
            "lab": self.lab,
            "position": self.position,
            "active": self.active,
            "archived": archived,
            "comment": self.comment,
            "seen": self.seen.strftime("%Y-%m-%d %X %Z") if self.seen else "",
            "modified": self.modified,
            "created": self.created,
            "acl_id": self.acl.id,
            "user": self.acl.is_user,
            "responsible": self.acl.is_responsible,
            "manager": self.acl.is_manager,
            "tech": self.acl.is_tech,
            "committee": self.acl.is_committee,
            "admin": self.acl.is_admin,
            "acl_created": start,
            "acl_modified": mod,
            "uid": self.uid,
            "brief": self.full(),
            "projects": self.project_names(),
            "password": True if self.hash else False,
            "first": self.first_login,
        }

    def info_acl(self) -> dict:
        """Return a summary of the user's status and ACL roles.

        Returns:
            Dictionary with status (active/archived/deactivated), roles,
            login, name, surname, last seen, and email.
        """
        if self.archived:
            status = "archived"
        elif self.active:
            status = "active"
        elif not self.active:
            status = "deactivated"
        else:
            status = ""
        return {
            "status": status,
            "user": self.acl.is_user,
            "responsible": self.acl.is_responsible,
            "manager": self.acl.is_manager,
            "tech": self.acl.is_tech,
            "committee": self.acl.is_committee,
            "admin": self.acl.is_admin,
            "login": self.login,
            "name": self.name,
            "surname": self.surname,
            "seen": self.seen.strftime("%Y-%m-%d %X %Z") if self.seen else "",
            "email": self.email,
        }

    def to_dict(self) -> dict:
        """Serialize the user to a compact dictionary.

        Returns:
            Dictionary with basic user fields.
        """
        return {
            "id": self.id,
            "login": self.login,
            "name": self.name,
            "fullname": self.full_name(),
            "surname": self.surname,
            "email": self.email,
            "phone": self.phone,
            "lab": self.lab,
            "position": self.position,
            "active": self.active,
            "comment": self.comment,
            "seen": self.seen.strftime("%Y-%m-%d %X %Z") if self.seen else "",
            "modified": self.modified,
            "uid": self.uid,
            "created": self.created,
        }


class SSHKey(db.Model):
    __tablename__ = "user_keys"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user = db.relationship("User", back_populates="user_keys")
    name = db.Column(db.String(128), nullable=False)
    public_key = db.Column(db.Text, nullable=False)
    fingerprint = db.Column(db.String(64), nullable=False)
    created = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    revoked = db.Column(db.DateTime(timezone=True), nullable=True)
    installed = db.Column(db.Boolean, default=False, nullable=False)
    __table_args__ = (
        db.UniqueConstraint(
            "user_id",
            "fingerprint",
            name="uq_user_keys_user_fingerprint",
        ),
        db.Index("ix_user_keys_user_id", "user_id"),
        db.Index("ix_user_keys_user_revoked", "user_id", "revoked"),
    )

    def __repr__(self):
        return f"<SSHKey {self.name!r}>"

    @staticmethod
    def parse(public_key: str) -> PKey:
        """
        Parse an SSH public key using Paramiko.

        Returns a Paramiko PKey object.
        """
        if not isinstance(public_key, str):
            raise ValueError("Public key must be a string")
        try:
            blob = PublicBlob.from_string(public_key.strip())
            return PKey.from_type_string(blob.key_type, blob.key_blob)
        except (SSHException, ValueError, TypeError) as exc:
            raise ValueError("Invalid or unsupported SSH public key") from exc

    @classmethod
    def add(cls, user: "User", name: str, public_key: str, ) -> "SSHKey":
        name = name.strip()
        if not name or len(name) > 128:
            raise ValueError("Invalid SSH key name")
        public = cls.parse(public_key)
        finger = public.fingerprint
        exist = cls.query.filter_by(user = user, fingerprint = finger).all()
        if exist:
            raise ValueError("SSH key already registered")
        canonical = f"{public.get_name()} {public.get_base64()}"
        key = cls(
            user=user,
            name=name,
            public_key=canonical,
            fingerprint=finger,
        )
        db.session.add(key)
        db.session.commit()
        return key

    @classmethod
    def owned(cls, user: str, include_revoked: bool = False, ) -> list["SSHKey"]:
        if include_revoked:
            query = cls.query.filter_by(user=user)
        else:
            query = cls.query.filter_by(user=user).filter(cls.revoked.is_(None))
        return query.order_by(cls.created.desc()).all()

    @classmethod
    def get(cls, key_id: int) -> "SSHKey | None":
        """Retrieve a key by its database ID."""
        return db.session.get(cls, key_id)

    @classmethod
    def find(cls, public: str, user:  "User | None" = None) -> "SSHKey | None":
        """
        Find an SSH key by its public key material.

        Ignores comments and textual formatting.
        Optionally restricts the search to a particular user.
        """
        key = cls.parse(public)
        fingerprint = key.fingerprint
        query = cls.query.filter_by(fingerprint=fingerprint)
        if user is not None:
            query = query.filter_by(user=user)
        return query.one_or_none()

    def rename(self, name: str):
        name = name.strip()
        if not name:
            raise ValueError("SSH key name can not be empty")
        if len(name) > 128:
            raise ValueError("SSH key name must be 128 characters or less")
        self.name = name
        db.session.commit()

    def revoke(self) -> None:
        """Revoke a key without deleting its audit history."""
        if self.revoked is None:
            self.revoked = dt.now(utc)
            db.session.commit()

    def activate(self) -> None:
        """Restore a previously revoked key."""
        if self.revoked is not None:
            self.revoked = None
            db.session.commit()

    @classmethod
    def delete(cls, user: str, key_id: int, ) -> "SSHKey | None":
        """Permanently delete a key belonging to a particular user."""
        key = cls.query.filter_by(user=user, id=key_id).one_or_none()
        if key is None:
            return None
        db.session.delete(key)
        db.session.commit()
        return key

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "uid": self.user_id,
            "name": self.name,
            "public_key": self.public_key,
            "fingerprint": self.fingerprint,
            "created": self.created.isoformat(),
            "revoked": (
                self.revoked.isoformat()
                if self.revoked else None
            ),
            "is_installed": self.installed,
        }

    @property
    def is_revoked(self) -> bool:
        return self.revoked is None

    @property
    def is_installed(self) -> bool:
        return self.installed is None


class Register(db.Model):
    """A new project registration request submitted through the web form."""

    __tablename__ = "register"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    ts = db.Column(db.DateTime(True))
    title = db.Column(db.String(256))
    responsible_first_name = db.Column(db.String(128))
    responsible_last_name = db.Column(db.String(128))
    responsible_position = db.Column(db.String(128))
    responsible_lab = db.Column(db.String(128))
    responsible_email = db.Column(db.String(128))
    responsible_phone = db.Column(db.String(10))
    description = db.Column(db.String)
    scientific_fields = db.Column(db.String(256))
    genci_committee = db.Column(db.String(128))
    numerical_methods = db.Column(db.String)
    computing_resources = db.Column(db.String)
    type = db.Column(db.String(1))
    cpu = db.Column(db.Integer, db.CheckConstraint("cpu>=0"))
    article_1 = db.Column(db.String)
    article_2 = db.Column(db.String)
    article_3 = db.Column(db.String)
    article_4 = db.Column(db.String)
    article_5 = db.Column(db.String)
    users = db.Column(db.String)
    project_management = db.Column(db.String)
    project_motivation = db.Column(db.String)
    processed = db.Column(db.Boolean)
    processed_ts = db.Column(db.DateTime(True))
    accepted = db.Column(db.Boolean)
    accepted_ts = db.Column(db.DateTime(True))
    accepted_skip = db.Column(db.Boolean)
    comment = db.Column(db.String)
    created = db.Column(db.Boolean)
    created_ts = db.Column(db.DateTime(True))
    approve = db.Column(db.Boolean)
    approve_ts = db.Column(db.DateTime(True))
    approve_skip = db.Column(db.Boolean)
    cloud_image = db.Column(db.String)
    cloud_number = db.Column(db.String)
    cloud_duration = db.Column(db.String)
    status = db.Column(db.String)

    def __repr__(self) -> str:
        """Return a string representation of the Register record."""
        return f"<Registration request {self.id}>"

    def project_type(self) -> str:
        """Return the project type in upper case.

        Returns:
            Upper-case single-letter type identifier.
        """
        return self.type.upper()

    def project_id(self) -> str:
        """Generate a unique project identifier for the registration request.

        Format: ``meso-<year>-<id>-<type>``

        Returns:
            Formatted project identifier string.
        """
        year = dt.now().year
        return f"meso-{year}-{self.id}-{self.project_type()}"

    def responsible_full_name(self) -> str:
        """Return the responsible person's full name.

        Returns:
            Capitalized full name, or an empty string if no name is
            available.
        """
        if self.responsible_first_name and self.responsible_last_name:
            return fn(self.responsible_first_name, self.responsible_last_name)
        if self.responsible_first_name:
            return fn(self.responsible_first_name, "")
        if self.responsible_last_name:
            return fn(self.responsible_last_name, "")
        return ""

    def get_users(self) -> list:
        """Parse the users field into a list of user dictionaries.

        The users field contains newline-separated entries with semicolon-
        delimited name, surname, email, and login.

        Returns:
            List of dictionaries with keys ``name``, ``last``, ``mail``,
            ``login``.
        """
        users = self.users.split("\n")
        return [
            {
                "name": name if name else "",
                "last": surname if surname else "",
                "mail": email if email else "",
                "login": login if login else "",
            }
            for x in users
            for name, surname, email, login in [process_register_user(x)]
        ]

    def cloud(self) -> list:
        """Return a formatted list of strings describing a cloud project.

        Includes registration ID, title, type, cloud configuration, and
        user information.

        Returns:
            List of formatted description strings.
        """
        users = []
        for u in self.get_users():
            user = fn(u["name"], u["last"])
            user += f" <{u['mail']}>" if u["mail"] else ""
            user += f" [{u['login']}]" if u["login"] else ""
            users.append(user)
        users_str = "\n".join(users)
        return [
            "",
            f"registration id: {self.id}",
            f"title: {self.title}",
            f"type: {self.project_type()}",
            f"cloud image: {self.cloud_image}",
            f"cloud instance number: {self.cloud_number}",
            f"cloud project duration: {self.cloud_duration}",
            f"responsible name: {self.responsible_full_name()}",
            f"users: {users_str}",
            f"description: {self.description}",
            f"request created: {self.ts}",
            f"mesocentre id: {self.project_id()}",
        ]

    def logs(self, obj: bool = False) -> list:
        """Return log entries associated with this registration request.

        Args:
            obj: If True, return the raw LogDB objects instead of dictionaries.

        Returns:
            List of log entry dictionaries (or LogDB objects).
        """
        logs = LogDB.query.filter_by(register=self).all()
        if obj:
            return logs
        return list(map(lambda x: x.to_dict(), logs))

    def to_dict(self) -> dict:
        """Serialize the registration request to a full dictionary.

        Returns:
            Dictionary with all request fields, parsed users, and computed
            identifiers.
        """
        return {
            "id": self.id,
            "ts": self.ts.strftime("%Y-%m-%d %X %Z"),
            "ts_full": self.ts.strftime("%c"),
            "title": self.title,
            **({"cloud_image": self.cloud_image} if self.cloud_image else {}),
            **({"cloud_number": self.cloud_number} if self.cloud_number else {}),
            **({"cloud_duration": self.cloud_duration} if self.cloud_duration else {}),
            "responsible_full_name": self.responsible_full_name(),
            "responsible_first_name": self.responsible_first_name,
            "responsible_last_name": self.responsible_last_name,
            "responsible_position": self.responsible_position,
            "responsible_lab": self.responsible_lab,
            "responsible_email": self.responsible_email,
            "responsible_phone": self.responsible_phone,
            "description": self.description,
            "scientific_fields": self.scientific_fields,
            "genci_committee": self.genci_committee,
            "numerical_methods": self.numerical_methods,
            "computing_resources": self.computing_resources,
            "cpu": self.cpu,
            "article_1": self.article_1,
            "article_2": self.article_2,
            "article_3": self.article_3,
            "article_4": self.article_4,
            "article_5": self.article_5,
            "users": self.get_users(),
            "project_management": self.project_management,
            "project_motivation": self.project_motivation,
            "processed": self.processed,
            "processed_ts": self.processed_ts,
            "accepted": self.accepted,
            "accepted_ts": self.accepted_ts,
            "comment": self.comment,
            "created": self.created,
            "created_ts": self.created_ts,
            "approve": self.approve,
            "approve_ts": self.approve_ts,
            "status": self.status,
            "type": self.project_type(),
            "meso_id": self.project_id(),
        }


class LogDB(db.Model):
    """An audit log entry recording an event in the system."""

    __tablename__ = "logs"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)

    created = db.Column(db.DateTime(True), default=dt.now(utc))
    event = db.Column(db.Text, nullable=False)

    author_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    author = db.relationship("User", foreign_keys=author_id)

    project_id = db.Column(db.Integer, db.ForeignKey("projects.id"))
    project = db.relationship("Project", foreign_keys=project_id)

    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    user = db.relationship("User", foreign_keys=user_id)

    articles_id = db.Column(db.Integer, db.ForeignKey("project_articles.id"))
    articles = db.relationship("ArticleDB", foreign_keys=articles_id)

    extension_id = db.Column(db.Integer, db.ForeignKey("project_extension.id"))
    extension = db.relationship("Extend", foreign_keys=extension_id)

    files_id = db.Column(db.Integer, db.ForeignKey("project_files.id"))
    files = db.relationship("File", foreign_keys=files_id)

    resources_id = db.Column(db.Integer, db.ForeignKey("project_resources.id"))
    resources = db.relationship("Resources", foreign_keys=resources_id)

    register_id = db.Column(db.Integer, db.ForeignKey("register.id"))
    register = db.relationship("Register", foreign_keys=register_id)

    def __repr__(self) -> str:
        """Return a string representation of the LogDB record."""
        return f"<Log event for project {self.project.get_name()}>"

    def brief(self) -> dict:
        """Return a brief summary of the log entry.

        Returns:
            Dictionary with ``created`` timestamp and ``event`` string.
        """
        event = self.event.capitalize()
        creator = self.author.full_name() if self.author else "Unknown author"
        return {"created": self.created, "event": f"{event} by {creator}"}

    def to_web(self) -> dict:
        """Serialize the log entry for web display.

        Truncates SSH key events to 50 characters on each side.

        Returns:
            Dictionary with project, item, category, date, and message.
        """
        event = self.event.capitalize()
        if "ssh" in event:
            event = event[:50] + "..." + event[-50:]
        creator = self.author.full_name() if self.author else "Unknown author"
        msg = f"{event} by {creator}"
        if self.project:
            item = self.project.name
            category = "project"
        elif self.register:
            item = self.register.project_id()
            category = "registration"
        elif self.user:
            item = self.user.full_name()
            category = "user"
        else:
            item = ""
            category = "unknown"
        return {
            "project": self.project.name if self.project else "",
            "item": item,
            "category": category,
            "date": self.created.strftime("%Y-%m-%d %X %Z"),
            "date_full": self.created.strftime("%c"),
            "message": msg,
        }

    def to_dict(self) -> dict:
        """Serialize the log entry to a compact dictionary.

        Returns:
            Dictionary with date, message, and a shortened message.
        """
        event = self.event[0].upper() + self.event[1:]
        creator = self.author.full_name() if self.author else "Unknown author"
        msg = f"{event} by {creator}"
        short = shorten(msg, width=50, placeholder="...")
        return {
            "date": self.created.strftime("%Y-%m-%d %X %Z"),
            "date_full": self.created.strftime("%c"),
            "message": short,
            "message_full": msg,
        }


class Tasks(db.Model):
    """A task queued for execution on the remote infrastructure."""

    __tablename__ = "tasks"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    action = db.Column(db.Text, nullable=False)

    author_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    author = db.relationship("User", foreign_keys=author_id)

    approve_id = db.Column(db.Integer, db.ForeignKey("users.id"),
                           nullable=False)
    approve = db.relationship("User", foreign_keys=approve_id)

    decision = db.Column(db.String(6),
                         db.CheckConstraint("decision IN ('accept', 'reject',"
                                            " 'ignore')"))
    processed = db.Column(db.Boolean)
    done = db.Column(db.Boolean)
    result = db.Column(db.Text, default=None)
    comment = db.Column(db.String, default=None)

    created = db.Column(db.DateTime(True), default=lambda: dt.now(utc), nullable=False)
    modified = db.Column(db.DateTime(True))

    uid = db.Column(db.Integer, db.ForeignKey("users.id"))
    user = db.relationship("User", foreign_keys=uid)

    pid = db.Column(db.Integer, db.ForeignKey("projects.id"))
    project = db.relationship("Project", foreign_keys=pid)

    eid = db.Column(db.Integer, db.ForeignKey("project_extension.id"))
    extension = db.relationship("Extend", foreign_keys=eid)

    def __repr__(self) -> str:
        """Return a string representation of the Tasks record."""
        return f"<Task queue record {self.id}>"

    def waiting(self) -> list:
        """Return all tasks that are processed, accepted, but not yet done.

        Returns:
            List of Tasks records ready for execution.
        """
        return self.query.filter_by(processed=True, done=False,
                                    decision="accept").all()

    def accept(self) -> "Tasks":
        """Mark the task as accepted and processed by the current user.

        Returns:
            The updated Tasks record.
        """
        self.decision = "accept"
        self.processed = True
        self.approve = current_user
        db.session.commit()
        return self

    def get_action(self):
        """Extract the action verb from the task's action string.

        Returns:
            One of: ``activate``, ``create``, ``assign``, ``update``,
            ``remove``, ``change``, ``ssh``, ``transformation``,
            ``extension``, ``activation``, ``renewal``.

        Raises:
            ValueError: If the action is not recognized.
        """
        act = self.action.split("|")[0]
        choices = ["activate", "create", "assign", "update", "remove", "change",
                   "transformation", "extension", "activation", "renewal",
                   "add",]
        if act not in choices:
            raise ValueError(f"The action '{act}' is not supported")
        return act

    def get_entity(self):
        """Extract the target entity from the task's action string.

        Returns:
            Entity string (e.g. ``"user"``, ``"resp"``, ``"proj"``, ``"ssh"``).
        """
        ent = self.action.split("|")[1]
        choices = ["user", "resp", "proj", "ssh"]
        if ent not in choices:
            raise ValueError(f"Element '{ent}' is not supported")
        return ent

    def decompose(self) -> tuple:
        """Split the action field into its constituent parts.

        The action field uses ``|`` as a delimiter with five parts:
        action, entity, login, project, description.

        Returns:
            Tuple of (act, entity, login, project, task).
        """
        try:
            act, entity, login, project, task = self.action.split("|")
        except ValueError:
            error(f"Failed process record {self.id}: {self.action}")
            act, entity, login, project, task = None, None, None, None, None
        return act, entity, login, project, task

    def brief(self) -> str:
        """Return a human-readable summary of the task action.

        Returns:
            String describing the task in plain English.
        """
        act, entity, login, project, task = self.decompose()
        verbs = [
            "create",
            "add",
            "assign",
            "delete",
            "remove",
            "activate",
            "transform",
            "extend",
            "renew",
        ]
        if act in verbs:
            if entity == "user":
                act += " a user "
            elif entity == "resp":
                act += " a responsible "
            else:
                act += " a project "
        elif act in ["ssh"]:
            act = "upload SSH key "
        elif act in ["update"]:
            act += " user's info "
        else:
            return act
        act = act[0].upper() + act[1:].lower()
        if self.author:
            act += f"by {self.author.full_name()}"
        else:
            act += "by Automatic Service"
        return act

    def short(self) -> str:
        """Return a short human-readable description of the task.

        Includes user and project details where applicable.

        Returns:
            Short description string.
        """
        act, entity, login, project, task = self.decompose()
        if entity == "project":
            return self.brief()
        if login:
            user = User.query.filter_by(login=login).first()
        else:
            user = None
        if act in ["create", "activate"]:
            task = task.split(" WITH ")[0]
            task = task.split(" AND PASSWORD")[0]
            act += f" a user with {task}"
            if project:
                act += f" for the project {project}"
        elif act in ["add", "assign", "delete", "remove"]:
            if user:
                act = task.replace(login, user.full())
        elif act == "update":
            if user and "email" in task:
                task = task.replace("email:", f"{user.email} ->")
            if user and "name" in task:
                task = task.replace("name:", f"{user.name} ->")
            if user and "surname" in task:
                task = task.replace("surname:", f"{user.surname} ->")
            act = f"Updating: {task}"
        return act

    def description(self) -> str:
        """Return a full description of the task action.

        Returns:
            Description string suitable for display.
        """
        act, entity, login, project, task = self.decompose()
        if act in ["create", "activate"]:
            if "new project" in task:
                return task
            act += f" a user with {task} for the project {project}"
        if act in ["transform", "extend", "renew"]:
            return task
        if act in ["assign", "remove"]:
            return task
        elif act in ["update"]:
            act += f" user info for {login} with following data: {task}"
        elif act in ["ssh"]:
            short = f"{task[:20]} ... {task[-20:]}"
            act = f"upload SSH public key: {short}"
        else:
            return act
        act = act[0].upper() + act[1:]
        if self.comment:
            act = act + " " + self.comment
        return act

    def notify(self) -> str:
        """Return the email address to notify about this task.

        Returns:
            Email address string, or empty string if no recipient found.
        """
        if "update" in self.action and self.project:
            return self.author.email
        elif ("change" in self.action) and ("password" in self.action):
            return self.user.email
        elif self.author and self.project:
            if self.project.responsible and self.project.responsible.email:
                return self.project.responsible.email
            else:
                return ""
        else:
            return ""

    def api(self) -> dict:
        """Return a compact API representation of the task.

        Returns:
            Dictionary with id, notify, pid, uid, action, user, project,
            entity, and task fields.
        """
        act, entity, login, project, task = self.decompose()
        return {
            "id": self.id,
            "notify": self.notify(),
            "pid": self.pid if self.pid else "",
            "uid": self.uid if self.uid else "",
            "action": act,
            "user": login,
            "project": project,
            "entity": entity,
            "task": task,
        }

    def to_dict(self) -> dict:
        """Serialize the task to a full dictionary.

        Includes description, action, decision, status, and result fields.

        Returns:
            Dictionary with complete task information.
        """
        if self.done:
            status = "done"
        elif self.processed:
            status = "processed"
        else:
            status = ""
        mod = self.modified.strftime("%Y-%m-%d %X %Z") if self.modified else ""
        result = {}
        if self.result:
            for line in self.result.split("\n\t"):
                line = line.strip()
                if line.startswith("Cmd:"):
                    result["command"] = (line.removeprefix("Cmd:")
                                         .replace("\\", "").strip())
                elif line.startswith("StdOut:"):
                    result["output"] = (line.removeprefix("StdOut:")
                                        .strip().split("\n"))
                elif line.startswith("StdErr:"):
                    result["errors"] = (line.removeprefix("StdErr:")
                                        .strip().split("\n"))
        return {
            "id": self.id,
            "description": self.description(),
            "action": self.brief(),
            "done": self.done,
            "author": self.author.full_name() if self.author else "",
            "approve": self.approve.full_name() if self.approve else "",
            "decision": self.decision,
            "processed": self.processed,
            "created": self.created.strftime("%Y-%m-%d %X %Z") if self.created else "",
            "status": status,
            "result": result,
            "comment": self.comment,
            "short": self.short(),
            "modified": mod,
        }
