"""Core domain classes for the Copernicus application.

Provides loggers, project management helpers, user management, task queuing,
and form base classes used throughout the page modules.
"""

from datetime import datetime as dt
from logging import debug, warning
from operator import attrgetter
from pathlib import Path

from flask import g
from flask_login import current_user
from flask_wtf import FlaskForm

from base import db
from base.database.schema import (
    ACLDB,
    ArticleDB,
    Extend,
    LogDB,
    Project,
    Register,
    Resources,
    Tasks,
    Thematic,
    User,
    SSHKey,
)
from base.email import Mail, ResponsibleMailingList, UserMailingList
from base.functions import calculate_ttl, create_visa, full_name

__author__ = "Matvey Sapunov"
__copyright__ = "Aix Marseille University"


class Log:
    """Base class for audit logging of system events.

    Provides methods for filtering log entries by date, project, register,
    or user, and committing new log entries with optional email notification.
    """

    def __init__(self, project=None, register=None, user=None):
        """Initialize a new Log instance.

        Creates a new LogDB entry and initializes the query filter.

        Args:
            project: Project model instance to associate with the log.
            register: Register model instance to associate with the log.
            user: User model instance to associate with the log.
        """
        self.log = LogDB(
            event="",
            author=current_user,
            project=project,
            register=register,
            user=user)
        self.query = LogDB().query
        self.send = True

    def before(self, date):
        """Return log entries before a given date.

        Args:
            date: Datetime threshold.

        Returns:
            List of LogDB entries created before the given date.
        """
        self.query = self.query.filter(LogDB.created < date)
        return self.list()

    def after(self, date):
        """Return log entries after a given date.

        Args:
            date: Datetime threshold.

        Returns:
            List of LogDB entries created on or after the given date.
        """
        self.query = self.query.filter(LogDB.created >= date)
        return self.list()

    def list(self):
        """Execute the current query and return matching log entries.

        Applies filters for project, register, and user if set.

        Returns:
            List of LogDB entries matching the current filters.
        """
        query = self.query
        if self.log.project:
            query = query.filter_by(project=self.log.project)
        if self.log.register:
            query = query.filter_by(register=self.log.register)
        if self.log.user:
            query = query.filter_by(user=self.log.user)
        return query.all()

    def commit(self, mail=None):
        """Save the log entry to the database and optionally send email.

        Args:
            mail: Optional Mail instance to send. If provided and
                ``self.send`` is True, the mail is started asynchronously.

        Returns:
            The event string of the logged entry.
        """
        db.session.add(self.log)
        db.session.commit()
        try:
            if mail and self.send:
                mail.start()
        except Exception:
            pass
        return self.log.event


class ProjectLog(Log):
    """Logger for project-related events.

    Provides convenience methods for logging common project lifecycle
    events such as creation, user management, renewals, extensions,
    and transformations. Each method commits the log entry and sends
    appropriate email notifications.
    """

    def __init__(self, project):
        """Initialize the ProjectLog for a specific project.

        Args:
            project: Project model instance.
        """
        super().__init__(project=project)
        self.project = project
        self.send = True

    def send_message(self, send=True):
        """Enable or disable email sending for the next log event.

        Args:
            send: True to enable email, False to suppress it.

        Returns:
            The ProjectLog instance for method chaining.
        """
        if send:
            self.send = True
        else:
            self.send = False
        return self

    def created(self):
        """Log that the project was created.

        Returns:
            The event string.
        """
        rid = self.project.ref.project_id()
        self.log.event = f"Project created out of request {rid}"
        return self.commit(Mail().project_new(self.project))

    def user(self, user):
        """Set the user associated with the next log event.

        Args:
            user: User model instance.

        Returns:
            The ProjectLog instance for method chaining.
        """
        self.log.user = user
        return self

    def responsible_assign(self, task):
        """Log a request to assign a new responsible person.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        self.log.event = (
            f"Made a request to assign a new responsible {task.user.full()}"
        )
        return self.user(task.user).commit(Mail().responsible_assign(task))

    def responsible_assigned(self, task):
        """Log that a new responsible person was assigned.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        self.log.event = (
            f"Assigned a new project responsible {task.user.full()}"
        )
        return self.user(task.user).commit(Mail().responsible_assigned(task))

    def responsible_attached(self, task):
        """Log that a responsible was attached (no notification).

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        self.log.event = f"Attached responsible {task.user.full()}"
        return self.user(task.user).commit(Mail().responsible_attached(task))

    def user_new(self, task):
        """Log that a new user was created.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        user = task.user
        self.log.event = f"User {user.full()} has been created"
        return self.commit(Mail().user_new(user))

    def user_create(self, task):
        """Log a request to create a new user.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        user = TmpUser().from_description(task.action)
        user.task = task
        self.log.event = f"Made a request to create a user {user.full()}"
        return self.commit(Mail().user_create(user))

    def user_created(self, task):
        """Log that a user creation request was executed.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        user = TmpUser().from_description(task.action)
        user.task = task
        self.log.event = f"User {user.full()} has been created"
        return self.commit(Mail().user_created(user))

    def user_activate(self, task):
        """Log a request to activate a user.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        self.log.event = f"Made a request to activate a user {task.user.full()}"
        return self.user(task.user).commit(Mail().user_activate(task))

    def user_activated(self, task):
        """Log that a user was activated.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        self.log.event = f"User {task.user.full()} has been activated"
        return self.user(task.user).commit(Mail().user_activated(task))

    def user_assign(self, task):
        """Log a request to assign a user to a project.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        self.log.event = f"Made a request to assign a user {task.user.full()}"
        return self.user(task.user).commit(Mail().user_assign(task))

    def user_assigned(self, task):
        """Log that a user was assigned to a project.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        self.log.event = f"User {task.user.full()} has been assigned"
        return self.user(task.user).commit(Mail().user_assigned(task))

    def user_attached(self, task):
        """Log that a user was attached (auto-processed).

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        self.log.event = f"User {task.user.full()} has been assigned"
        return self.user(task.user).commit(Mail().user_attached(task))

    def user_delete(self, task):
        """Log a request to delete a user from a project.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        self.log.event = f"Made a request to delete user {task.user.full()}"
        return self.user(task.user).commit(Mail().user_delete(task))

    def user_deleted(self, task):
        """Log that a user was deleted from a project.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        self.log.event = f"User {task.user.full()} has been deleted"
        return self.user(task.user).commit(Mail().user_deleted(task))

    def renew(self, extension):
        """Log a request to renew a project's allocation.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        article = "an exceptional" if extension.exception else "a"
        self.log.event = (
            f"Made {article} request to renew project for {extension.hours}"
            f" hour(s)"
        )
        self.log.extension = extension
        return self.commit(Mail().project_renew(extension))

    def renewed(self, extension):
        """Log that a renewal request was processed.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        self.log.event = (
            f"Renewal request for {extension.hours} hour(s) has been processed"
        )
        self.log.extension = extension
        return self.commit(Mail().project_renewed(extension))

    def extend(self, extension):
        """Log a request to extend a project's allocation.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        article = "an exceptional" if extension.exception else "a"
        self.log.event = (
            f"Made {article} request to extend project for {extension.hours} "
            f"hour(s)"
        )
        self.log.extension = extension
        return self.commit(Mail().project_extend(extension))

    def extended(self, extension):
        """Log that an extension request was processed.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        self.log.event = (
            f"Extension request for {extension.hours} hour(s) has been processed"
        )
        self.log.extension = extension
        return self.commit(Mail().project_extended(extension))

    def transform(self, extension):
        """Log a request to transform a project's type.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        self.log.event = "Transformation request has been registered"
        self.log.extension = extension
        return self.commit(Mail().project_transform(extension))

    def transformed(self, extension):
        """Log that a transformation request was processed.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        self.log.event = (
            f"Transformation to type {extension.transform} finished "
            f"successfully"
        )
        self.log.extension = extension
        return self.commit(Mail().project_transformed(extension))

    def activate(self, extension):
        """Log a request to activate a suspended project.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        self.log.event = "Activation request has been registered"
        self.log.extension = extension
        return self.commit(Mail().project_activate(extension))

    def activated(self, extension):
        """Log that an activation request was processed.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        self.log.event = "Activation request has been processed"
        self.log.extension = extension
        return self.commit(Mail().project_activated(extension))

    def accept(self, extension):
        """Log that an allocation request was accepted.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        prefix = self._prefix(extension)
        self.log.event = (
            f"{prefix} request for {extension.hours} hours"
            f" is accepted"
        )
        self.log.extension = extension
        return self.commit(Mail().allocation_accepted(extension, prefix))

    def ignore(self, extension):
        """Log that an allocation request was ignored.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        prefix = self._prefix(extension)
        self.log.event = (
            f"{prefix} request for {extension.hours} hours is ignored"
        )
        self.log.extension = extension
        return self.commit(Mail().allocation_ignored(extension, prefix))

    def reject(self, extension):
        """Log that an allocation request was rejected.

        Args:
            extension: Extend record.

        Returns:
            The event string.
        """
        prefix = self._prefix(extension)
        self.log.event = (
            f"{prefix} request for {extension.hours} hours is rejected"
        )
        self.log.extension = extension
        return self.commit(Mail().allocation_rejected(extension, prefix))

    def activity_report(self, file_rec):
        """Log that an activity report was saved.

        Args:
            file_rec: File record for the saved report.

        Returns:
            The event string.
        """
        file_name = file_rec.path
        self.log.event = (
            f"Activity report saved on the server in the file {file_name}"
        )
        mail = Mail().report_uploaded(file_rec).attach_file(file_name)
        return self.commit(mail)

    def expired(self):
        """Log that the project has expired and been deactivated.

        Returns:
            The event string.
        """
        self.log.event = "The project has expired and been deactivated"
        return self.commit(Mail().project_expired(self.project))

    def expire_warning(self):
        """Log that an expiration warning was sent.

        Returns:
            The event string.
        """
        self.log.event = "Expiring message sent"
        return self.commit(Mail().project_expiring(self.project))

    def event(self, message):
        """Log an arbitrary event message.

        Args:
            message: Event description.

        Returns:
            The event string.
        """
        self.log.event = message.lower()
        return self.commit()

    def _prefix(self, rec):
        """Determine the human-readable prefix for an allocation record.

        Args:
            rec: Extend record.

        Returns:
            ``"transformation"``, ``"extension"``, ``"activation"``, or
            ``"renewal"``.
        """
        if rec.extend:
            if rec.transform.strip():
                return "transformation"
            else:
                return "extension"
        elif rec.activate:
            return "activation"
        else:
            return "renewal"


class RequestLog(Log):
    """Logger for registration/pending project request events."""

    def __init__(self, project):
        """Initialize the RequestLog for a pending registration.

        Args:
            project: Register record instance.
        """
        super().__init__(register=project)
        self.pending = project

    def visa_received(self):
        """Log that a signed visa was received.

        Returns:
            The event string.
        """
        self.log.event = "Visa received"
        return self.commit(Mail().visa_received(self.pending))

    def visa_resent(self):
        """Log that a visa was resent.

        Returns:
            The event string.
        """
        self.log.event = f"Visa re-sent to {self.pending.responsible_email}"
        return self.commit(Mail().visa_resent(self))

    def visa_sent(self):
        """Log that a visa was sent.

        Returns:
            The event string.
        """
        self.log.event = f"Visa sent to {self.pending.responsible_email}"
        return self.commit(Mail().visa_sent(self))

    def visa_skip(self):
        """Log that the visa sending step was skipped.

        Returns:
            The event string.
        """
        self.log.event = "Visa sending step has been skipped"
        return self.commit(Mail().visa_skip(self))

    def create(self, project=None):
        """Log that a project was created from the registration request.

        Args:
            project: Optional Project instance.

        Returns:
            The event string.
        """
        meso = self.pending.project_id()
        if project:
            name = project.get_name()
            self.log.project = project
            self.log.event = f"Create project {name} from request {meso}"
        else:
            self.log.event = f"Create project from request {meso}"
        return self.commit()

    def user_del(self, user):
        """Log that a user was removed from the registration.

        Args:
            user: User identifier string.

        Returns:
            The event string.
        """
        self.log.event = f"Remove user {user}"
        return self.commit()

    def user_add(self, user):
        """Log that a user was added to the registration.

        Args:
            user: User identifier string.

        Returns:
            The event string.
        """
        self.log.event = f"Add user {user}"
        return self.commit()

    def user_change(self, info):
        """Log that user information was changed in the registration.

        Args:
            info: Description of changes.

        Returns:
            The event string.
        """
        self.log.event = f"Change user info: {info}"
        return self.commit()

    def request_change(self, info):
        """Log that the registration request information was changed.

        Args:
            info: Description of changes.

        Returns:
            The event string.
        """
        self.log.event = f"Change request info: {info}"
        return self.commit()

    def approve(self):
        """Log that the project registration was approved.

        Returns:
            The event string.
        """
        self.log.event = "Project software requirements approved"
        return self.commit(Mail().pending_approve(self))

    def reset(self):
        """Log that the project creation process was reset.

        Returns:
            The event string.
        """
        self.log.event = "Project creation process has been reset"
        return self.commit(Mail().pending_reset(self))

    def reject(self, message):
        """Log that the project creation request was rejected.

        Args:
            message: Rejection reason.

        Returns:
            The event string.
        """
        self.log.event = "Project creation request rejected"
        return self.commit(Mail().pending_reject(self, message))

    def ignore(self):
        """Log that the project creation request was ignored.

        Returns:
            The event string.
        """
        self.log.event = "Project creation request ignored"
        return self.commit(Mail().pending_ignore(self))


class UserLog(Log):
    """Logger for user-related events such as activation, ACL changes, and
    password management."""

    def __init__(self, user):
        """Initialize the UserLog for a specific user.

        Args:
            user: User model instance.
        """
        super().__init__(user=user)
        self.user = user

    def restored(self):
        """Log that the user was restored from archive.

        Returns:
            The event string.
        """
        self.log.event = f"User {self.user.full()} restored"
        return self.commit()

    def archived(self):
        """Log that the user was archived.

        Returns:
            The event string.
        """
        self.log.event = f"User {self.user.full()} archived"
        return self.commit()

    def activated(self):
        """Log that the user was activated.

        Returns:
            The event string.
        """
        self.log.event = f"User {self.user.full()} activated"
        return self.commit()

    def deactivated(self):
        """Log that the user was deactivated.

        Returns:
            The event string.
        """
        self.log.event = f"User {self.user.full()} deactivated"
        return self.commit()

    def goodbye(self):
        """Log a goodbye notification.

        Returns:
            The event string.
        """
        self.log.event = "Sending goodbye notification"
        return self.commit(Mail().user_goodbye(self.user))

    def acl(self, acl):
        """Log ACL permission changes.

        Args:
            acl: Dictionary mapping permission names to boolean values.

        Returns:
            The event string.
        """
        result = []
        for name, value in acl.items():
            result.append(f"{name} to {value}")
        self.log.event = f"Set ACL permissions: {'; '.join(result)}"
        return self.commit()
    def key_remove(self, key):
        """Log an SSH key remove request.

        Args:
            key: SSH public key string.

        Returns:
            The event string.
        """
        self.log.event = f"Remove SSH key {key}"
        return self.commit()

    def key_removed(self, key):
        """Log that an SSH key was successfully removed.

        Args:
            key: SSH public key string.

        Returns:
            The event string.
        """
        self.log.event = f"Removed SSH key {key}"
        return self.commit(Mail().key_removed(self, key))

    def key_upload(self, key):
        """Log an SSH key upload request.

        Args:
            key: SSH public key string.

        Returns:
            The event string.
        """
        self.log.event = f"Upload SSH key {key}"
        return self.commit()

    def key_uploaded(self, key):
        """Log that an SSH key was successfully uploaded.

        Args:
            key: SSH public key string.

        Returns:
            The event string.
        """
        self.log.event = f"Uploaded SSH key {key}"
        return self.commit(Mail().key_installed(self, key))

    def password_changed(self):
        """Log that the password was changed.

        Returns:
            The event string.
        """
        self.log.event = "Password has been changed"
        return self.commit()

    def password_reset(self, passwd):
        """Log that the password was reset and send the new password.

        Args:
            passwd: New plain-text password.

        Returns:
            The event string.
        """
        self.log.event = "Password has been reset"
        return self.commit(Mail().user_password(self, passwd))

    def user_update(self, info):
        """Log a request to update user information.

        Args:
            info: Dictionary of changed fields with new values.

        Returns:
            The event string.
        """
        changes = []
        for name, value in info.items():
            old = getattr(self.user, name)
            prop = name.capitalize()
            changes.append(f"{prop} change: {old} -> {value}")
        self.log.event = "; ".join(changes)
        return self.commit(Mail().user_update(self))

    def user_updated(self, task):
        """Log that user modifications were applied.

        Args:
            task: Tasks record.

        Returns:
            The event string.
        """
        full = task.user.full()
        self.log.event = f"Modifications for user {full} has been applied"
        return self.commit(Mail().user_updated(self))

    def info_update(self, info=None, acl=None, projects=None, active=None):
        """Log a comprehensive user information update request.

        Captures changes to info fields, ACL roles, project membership,
        and active status.

        Args:
            info: Dictionary of info field changes.
            acl: Dictionary of ACL role changes.
            projects: List of projects.
            active: New active status.

        Returns:
            The event string.
        """
        changes = []
        if info is not None:
            for name, value in info.items():
                old = getattr(self.user, name)
                prop = name.capitalize()
                changes.append(f"{prop} change: {old} -> {value}")
        if acl is not None:
            for name, value in acl.items():
                old = getattr(self.user.acl, name)
                changes.append(f"ACL {name} change {old} -> {value}")
        if active is not None:
            old = self.user.active
            changes.append(f"Set active status from {old} to '{active}'")
        if projects is not None:
            old = self.user.project_names()
            for name in projects:
                if name in old:
                    changes.append(f"Add to project {name}")
                else:
                    changes.append(f"Remove from project {name}")
        result = "; ".join(changes)
        self.log.event = f"User information changes requested: {result}"
        return self.commit(Mail().user_update(self))


class Extensions:
    """Manager for project extension/renewal/transformation requests.

    Provides methods for querying, processing (accept, reject, ignore),
    and transforming allocation requests.
    """

    def __init__(self, eid=None):
        """Initialize the Extensions manager.

        Args:
            eid: Optional extension ID to work with a specific record.
        """
        if eid:
            self.id = eid
        else:
            self.id = False
        self.queue = Extend().query
        self.cpu = None
        self.extend = None
        self.rec = None
        self.ext = Extend

    def history(self, reverse=True):
        """Return all extension records sorted by creation date.

        Args:
            reverse: Sort descending (most recent first) if True.

        Returns:
            List of Extend records.
        """
        records = self.records()
        return sorted(records, key=attrgetter("created"), reverse=reverse)

    def unprocessed(self):
        """Return extension requests that have not been processed yet.

        Returns:
            List of Extend records with ``processed=False``.
        """
        return self.queue.filter_by(processed=False).all()

    def pending(self):
        """Return accepted but not-yet-executed extension requests.

        Returns:
            List of API-style dictionaries for pending extensions.
        """
        recs = (
            self.queue.filter_by(processed=True)
            .filter_by(accepted=True)
            .filter_by(done=False)
            .all()
        )
        return list(map(lambda x: x.api(), recs))

    def records(self):
        """Return all extension records, or a single one if an ID is set.

        Returns:
            List or single Extend record.
        """
        if self.id:
            return self.record()
        return self.queue.all()

    def record(self):
        """Return the specific extension record identified by ``self.id``.

        Returns:
            Single Extend record.

        Raises:
            ``sqlalchemy.orm.exc.NoResultFound`` if the ID is not found.
        """
        if not self.id:
            return self.records()
        return self.queue.filter_by(id=self.id).one()

    @staticmethod
    def _process(record):
        """Mark an extension record as processed by the current user.

        Args:
            record: Extend record.

        Returns:
            The updated Extend record.
        """
        record.processed = True
        record.approve = current_user
        db.session.commit()
        return record

    def ignore(self):
        """Ignore an extension request.

        Returns:
            The updated Extend record.

        Raises:
            ValueError: If the request has already been processed.
        """
        record = self.record()
        if record.processed:
            raise ValueError("This request has been already processed")
        record.accepted = False
        record.decision = "Extension request has been ignored"
        return self._process(record)

    def reject(self, note):
        """Reject an extension request with a note.

        Args:
            note: Rejection reason.

        Returns:
            The updated Extend record.

        Raises:
            ValueError: If the request has already been processed.
        """
        record = self.record()
        if record.processed:
            raise ValueError("This request has been already processed")
        record.accepted = False
        record.decision = note
        return self._process(record)

    def transform(self, note):
        """Process a transformation request.

        Args:
            note: Decision note.

        Returns:
            The updated Extend record.

        Raises:
            ValueError: If the request has already been processed or is
                not a transformation request.
        """
        self.rec = self.record()
        if self.rec.processed:
            raise ValueError("This request has been already processed")
        self.rec.decision = note
        if not self.rec.transform:
            raise ValueError("This request is not transformation one")
        self.rec.accepted = True
        return self._process(self.rec)

    def accept(self, note):
        """Accept an extension request with optional adjustments.

        Allows manual override of the extension type (extend/renew) and
        CPU hour value.

        Args:
            note: Decision note.

        Returns:
            The updated Extend record.

        Raises:
            ValueError: If the request has already been processed.
        """
        self.rec = self.record()
        if self.rec.processed:
            raise ValueError("This request has been already processed")
        self.rec.decision = note

        if (self.extend is True or self.extend is False) and \
                self.rec.extend is not self.extend:
            self.rec.extend = self.extend
            self.rec.decision += (
                f"\nExtension option was manually set to {self.extend}"
            )
        if self.cpu and (self.rec.hours != self.cpu):
            self.rec.hours = self.cpu
            self.rec.decision += f"\nCPU value was manually set to {self.cpu}"

        self.rec.accepted = True
        return self._process(self.rec)


class TmpUser:
    """Represents a user that has to be added to the system and does not yet
    exist in the database."""

    def __init__(self):
        """Initialize a temporary user with default values."""
        self.login = None
        self.name = None
        self.surname = None
        self.email = None
        self.is_user = True
        self.is_responsible = False
        self.is_manager = False
        self.is_tech = False
        self.is_committee = False
        self.is_admin = False
        self.comment = ""

    def __repr__(self):
        """Return a string representation of the TmpUser."""
        return f"<TmpUser {self.login}>"

    def description(self):
        """Create a task description string from the TmpUser attributes.

        The description encodes login, name, surname, email, ACL roles,
        and optional comment in a pipe-delimited format.

        Returns:
            Task description string.

        Raises:
            ValueError: If login, name, surname, or email are not set.
        """
        if not all([self.login, self.name, self.surname, self.email]):
            raise ValueError("Login and name and surname are required")
        user = (f"login: {self.login} and name: {self.name} and "
                f"surname: {self.surname} and email: {self.email}")
        acl = (f"user: {self.is_user}, responsible: {self.is_responsible}, "
               f"manager: {self.is_manager}, tech: {self.is_tech}, "
               f"committee: {self.is_committee}, admin: {self.is_admin}")
        if self.comment:
            return f"{user} WITH ACL {acl} COMMENT: {self.comment}"
        return f"{user} WITH ACL {acl}"

    def from_description(self, action):
        """Populate TmpUser properties from a task action string.

        Args:
            action: Task action string containing user description.

        Returns:
            The TmpUser instance with populated fields.
        """
        description = action.split("|")[-1]
        user_part, sep, service_part = description.partition(" WITH ACL ")
        for i in user_part.split(" and "):
            if "login" in i:
                self.login = i.replace("login: ", "").strip()
            elif "surname" in i:
                self.surname = i.replace("surname: ", "").strip()
            elif "name" in i:
                self.name = i.replace("name: ", "").strip()
            elif "email" in i:
                self.email = i.replace("email: ", "").strip()

        acl_part, sep, comment_part = service_part.partition(" COMMENT: ")
        if comment_part:
            self.comment = comment_part.strip()
        roles = ["user", "responsible", "manager", "tech", "committee", "admin"]
        for acl in acl_part.split(", "):
            for role in roles:
                if role not in acl:
                    continue
                condition = f"{role}: True"
                tmp = True if condition in acl.strip() else False
                self.__setattr__(f"is_{role}", tmp)
        return self

    def full(self):
        """Return a full human-readable identifier for the temporary user.

        Format: ``Full Name <email> [login]``

        Returns:
            Formatted user string.
        """
        nom = full_name(self.name, self.surname)
        return f"{nom} <{self.email}> [{self.login}]"

    def full_name(self):
        """Return the user's capitalized full name.

        Returns:
            Properly capitalized full name.
        """
        return full_name(self.name, self.surname)


class Pending:
    """Manages pending project registration requests.

    Provides workflow methods for approval, visa creation/sending,
    and project creation from registration records.
    """

    def __init__(self, rid=None):
        """Initialize the Pending manager.

        Args:
            rid: Optional registration ID. If provided, loads the
                corresponding Register record.
        """
        self.pending = Register.query.filter_by(id=rid).first()
        self.action = None
        self.result = None

    def verify(self):
        """Verify that the pending record exists and the user has access.

        Checks that the current user has admin permission or is in the
        ACL for the project type.

        Returns:
            The Register record.

        Raises:
            ValueError: If the record is not set, access is denied, or
                the request is in a final state (created/ignored/rejected).
        """
        if not self.pending:
            raise ValueError("Register project record is not set!")
        if "admin" in g.permissions:
            return self.pending
        if self.pending.type not in g.project_config:
            debug(f"Type {self.pending.type} absent in project configuration")
            acl = []
        else:
            acl = g.project_config[self.pending.type].get("acl", [])
        user_allowed = current_user.login in acl
        role_allowed = set(acl).intersection(set(g.permissions))
        if (not user_allowed) and (not role_allowed):
            raise ValueError("Processing of new project record is not allowed")
        if self.pending.status in ["created", "ignored", "rejected"]:
            raise ValueError(
                f"Request {self.pending.project_id()} is in final state:"
                f" {self.pending.status}"
            )
        return self.pending

    def create(self, users):
        """Create a project from a registration request.

        Validates requirements, creates the Project record with resources,
        and queues tasks for user assignment/creation.

        Args:
            users: List of processed user form results (User objects or
                None for skipped users).

        Returns:
            The Pending instance after committing changes.
        """
        record = self.verify()
        if record.status not in ["received", "skipped"]:
            raise ValueError("Visa haven't been received yet!")
        total = Project.query.count()
        name = f"{record.type}{total + 1}"
        responsible = list(filter(lambda x: x.resp, users))[0]
        titles = [getattr(record, f"article_{i}") for i in range(1, 6) if
                  getattr(record, f"article_{i}", "") != ""]
        articles = map(lambda x: ArticleDB(info=x, user=responsible), titles)
        thematic = Thematic.query.filter_by(name=record.genci_committee).first()
        if not thematic:
            raise ValueError(f"No thematic found '{record.genci_committee}'")
        proj = Project(
            title=record.title,
            description=record.description,
            scientific_fields=record.scientific_fields,
            thematic=thematic,
            numerical_methods=record.numerical_methods,
            computing_resources=record.computing_resources,
            project_management=record.project_management,
            project_motivation=record.project_motivation,
            active=False,
            comment=record.comment,
            ref=record,
            priority=0,
            type=record.type,
            created=dt.now(),
            approve=current_user,
            name=name,
            responsible=responsible,
            users=users,
            articles=list(articles),
            resources=Resources(
                approve=current_user,
                valid=True,
                cpu=record.cpu,
                type=record.type,
                project=name,
                ttl=calculate_ttl(record.type),
                treated=False,
            ),
        )
        TaskQueue().project(proj).project_create().task.accept()
        for user in users:
            u = TmpUser()
            u.login = user.login
            u.name = user.name
            u.surname = user.surname
            u.email = user.email
            u.is_user = True
            if user.action == "assign" and user.resp:
                TaskQueue().project(proj).responsible_assign(user).task.accept()
            elif user.action == "assign" and not user.resp:
                TaskQueue().project(proj).user_assign(user).task.accept()
            elif user.action == "create" and user.resp:
                u.is_responsible = True
                TaskQueue().project(proj).responsible_create(u).task.accept()
            elif user.action == "create" and not user.resp:
                TaskQueue().project(proj).user_create(u).task.accept()
        db.session.add(proj)
        self.result = RequestLog(record).create(proj)
        record.status = "created"
        record.processed = True
        record.processed_ts = dt.now()
        return self.commit()

    def visa_create(self, resend=False):
        """Create visa documents and send them to the responsible person.

        Generates PDF visa files, attaches them to an email, and updates
        the registration status.

        Args:
            resend: Whether this is a resend of an already-sent visa.

        Returns:
            The Pending instance after committing changes.
        """
        record = self.verify()
        name = record.project_id()
        if not resend and record.status != "approved":
            raise ValueError(f"Project {name} has to be approved first!")
        if resend and record.status not in ["sent", "resent"]:
            raise ValueError(f"Wrong status for visa resend: {record.status}")
        mail = Mail()
        u_list = mail.cfg.get("DEFAULT", "USER_LIST", fallback=None)
        r_list = mail.cfg.get("DEFAULT", "RESPONSIBLE_LIST", fallback=None)
        record.user_list = str(u_list) if u_list else ""
        record.resp_list = str(r_list) if r_list else ""
        path = create_visa(record)
        if not path:
            raise ValueError("Failed to generate visa document")
        mail.registration(record).visa_attach(path).start()
        map(lambda x: Path(x).unlink(), path)
        debug("Temporary file(s) was deleted")
        if resend:
            record.status = "resent"
            self.result = RequestLog(record).visa_resent()
        else:
            record.status = "sent"
            self.result = RequestLog(record).visa_sent()
        return self.commit()

    def visa_skip(self):
        """Skip the visa step when a visa is not required.

        Returns:
            The Pending instance after committing changes.
        """
        record = self.verify()
        if record.status != "approved":
            raise ValueError(
                f"Cant skip not approved record: {record.status}"
            )
        record.status = "skipped"
        self.result = RequestLog(record).visa_skip()
        return self.commit()

    def visa_received(self):
        """Mark the visa as received.

        Returns:
            The Pending instance after committing changes.
        """
        record = self.verify()
        if record.status not in ["sent", "resent"]:
            raise ValueError(f"Record status is not 'sent': {record.status}")
        record.status = "received"
        self.result = RequestLog(record).visa_received()
        return self.commit()

    def approve(self):
        """Approve the project registration (first step to project creation).

        Returns:
            The Pending instance after committing changes.
        """
        record = self.verify()
        if record.status and len(record.status) > 0:
            raise ValueError(
                f"Record status is not empty: {record.status}\n"
                "Probably you should reset it"
            )
        record.status = "approved"
        self.result = RequestLog(record).approve()
        return self.commit()

    def reset(self):
        """Reset the project creation process.

        Clears the status and sets processed to False.

        Returns:
            The Pending instance after committing changes.
        """
        record = self.verify()
        record.status = ""
        self.result = RequestLog(record).reset()
        return self.commit()

    def ignore(self):
        """Ignore the project creation request.

        Returns:
            The Pending instance after committing changes.
        """
        record = self.verify()
        record.status = "ignored"
        self.result = RequestLog(record).ignore()
        return self.commit()

    def reject(self, message):
        """Reject the project creation request.

        Args:
            message: Rejection reason.

        Returns:
            The Pending instance after committing changes.
        """
        record = self.verify()
        record.status = "rejected"
        record.comment = message
        self.result = RequestLog(record).reject(message)
        return self.commit()

    def commit(self):
        """Commit all pending changes to the database.

        Returns:
            The Pending instance.
        """
        db.session.commit()
        return self


class TaskRepository:
    """Repository for Tasks ORM operations."""

    def __init__(self, session):
        """Initialize the repository with a SQLAlchemy session.

        Args:
            session: SQLAlchemy session instance.
        """
        self.session = session

    def get(self, task_id):
        """Get a task by ID, or None if not found.

        Args:
            task_id: Tasks record ID.

        Returns:
            Tasks record or None.
        """
        return self.session.get(Tasks, task_id)

    def exists(self, task_id: int) -> bool:
        """Check whether a task exists in the database.

        Args:
            task_id: Tasks record ID.

        Returns:
            True if the task exists, False otherwise.
        """
        return self.session.query(
            self.session.query(Tasks).filter(Tasks.id == task_id).exists()
        ).scalar()


class Task:
    """Processes task status updates and performs actions associated with
    a task queue entry.

    Each task represents an operation to be performed on the remote
    infrastructure (create user, assign responsible, etc.).
    """

    def __init__(self, task):
        """Wrap a Tasks record with processing methods.

        Args:
            task: Tasks record to process.
        """
        self.task = task
        self.id = task.id

    def is_processed(self):
        """Check whether the task has been processed.

        Returns:
            The ``processed`` field value from the task record.
        """
        return self.task.processed

    def done(self, result=None):
        """Mark the task as done and optionally store a result string.

        Args:
            result: Optional result string from task execution.

        Returns:
            The updated Tasks record.
        """
        self.task.done = True
        if result:
            self.task.result = result
        return self.commit()

    def accept(self):
        """Accept the task for execution and notify tech staff.

        Returns:
            The updated Tasks record.
        """
        self.task.decision = "accept"
        Mail().task_accepted(self.task).send()
        return self.process()

    def ignore(self):
        """Ignore the task (negative decision, no execution needed).

        Returns:
            The updated Tasks record.
        """
        self.task.decision = "ignore"
        self.process()
        return self.done()

    def reject(self):
        """Reject the task and notify tech staff.

        Returns:
            The updated Tasks record.
        """
        self.task.decision = "reject"
        Mail().task_rejected(self.task).send()
        self.process()
        return self.done()

    def get_action(self):
        """Extract the action verb from the task's action string.

        Returns:
            One of: ``activate``, ``create``, ``assign``, ``update``,
            ``remove``, ``change``, ``ssh``, ``transformation``,
            ``extension``, ``activation``, ``renewal``.

        Raises:
            ValueError: If the action is not recognized.
        """
        act = self.task.action.split("|")[0]
        choices = ["activate", "create", "assign", "update", "remove", "change",
                   "ssh", "transformation", "extension", "activation",
                   "renewal"]
        if act not in choices:
            raise ValueError(f"The action '{act}' is not supported")
        return act

    def get_entity(self):
        """Extract the target entity from the task's action string.

        Returns:
            Entity string (e.g. ``"user"``, ``"resp"``, ``"proj"``).
        """
        return self.task.action.split("|")[1]

    def get_description(self):
        """Extract the description from the last segment of the action string.

        Returns:
            Description string.
        """
        return self.task.action.split("|")[-1]

    def process(self):
        """Mark the task as processed by the current user.

        Sets ``processed`` to True, records the approving user, and
        commits.

        Returns:
            The updated Tasks record.
        """
        self.task.processed = True
        self.task.approve = current_user
        return self.commit()

    def commit(self):
        """Commit changes to the database.

        Returns:
            The updated Tasks record.
        """
        db.session.commit()
        return self.task

    def user_new(self):
        """Create a new user, set password, add to mailing lists, and log.

        Returns:
            The event string from the project log.
        """
        project = self.task.project
        self.task.user.passwd = self.task.user.reset_password()
        self.task.user.active = True
        self.task.user.archived = None
        UserMailingList().add(self.task.user.email, self.task.user.full_name())
        if self.task.user.acl.is_responsible:
            ResponsibleMailingList().add(self.task.user.email, self.task.user.full_name())
        return ProjectLog(project).user_new(self.task)

    def user_create(self):
        """Create a new user from a task or update existing user.

        Handles both new user creation and attaching existing users to
        a project. Sends welcome email and manages mailing lists.

        Returns:
            The event string from the project log.

        Raises:
            ValueError: If the project reference is empty.
        """
        if not self.task.author_id:
            return self.user_new()
        if not self.task.project:
            raise ValueError("Project reference is empty, can't create user")
        project = self.task.project
        tmp_user = TmpUser().from_description(self.task.action)
        user = User.query.filter_by(login=tmp_user.login).first()
        if not user:
            user = User(login=tmp_user.login,
                        name=tmp_user.name,
                        surname=tmp_user.surname,
                        email=tmp_user.email,
                        active=True,
                        archived = None,
                        project=[project],
                        created=dt.now(),
                        comment=tmp_user.comment,
                        acl=ACLDB(is_user=tmp_user.is_user,
                                  is_responsible=tmp_user.is_responsible,
                                  is_tech=tmp_user.is_tech,
                                  is_manager=tmp_user.is_manager,
                                  is_committee=tmp_user.is_committee,
                                  is_admin=tmp_user.is_admin))
            db.session.add(user)
        else:
            if user.name != tmp_user.name:
                user.name = tmp_user.name
            if user.surname != tmp_user.surname:
                user.surname = tmp_user.surname
            if user.email != tmp_user.email:
                user.email = tmp_user.email
            user.active = True
            user.archived = None
            user.acl.is_user = True
            user.comment = tmp_user.comment,
        g.user_list.append(tmp_user.login)
        if user not in project.users:
            project.users.append(user)
        if not getattr(user, "passwd", None):
            user.passwd = user.reset_password()
        if not "TEMPORARY USER" in tmp_user.comment:
            Mail().user_new(user).start()
            UserMailingList().add(user.email, user.full_name())
        if user.acl.is_responsible:
            project.responsible = user
            ResponsibleMailingList().add(user.email, user.full_name())
        return ProjectLog(project).user_created(self.task)

    def user_update(self):
        """Update user information (name, surname, email) from a task.

        Manages mailing list subscriptions for email changes.

        Returns:
            The event string from the user log.
        """
        description = self.get_description()
        user = self.task.user
        old_email = user.email if "email" in description else None

        for i in description.split(" and "):
            if "surname" in i and hasattr(user, "surname"):
                user.surname = i.replace("surname: ", "").strip()
            elif "name" in i and hasattr(user, "name"):
                user.name = i.replace("name: ", "").strip()
            elif "email" in i and hasattr(user, "email"):
                user.email = i.replace("email: ", "").strip()

        if old_email:
            UserMailingList().unsubscribe(old_email)
            UserMailingList().add(user.email, user.full_name())
            if user.acl.is_responsible:
                ResponsibleMailingList().unsubscribe(old_email)
                ResponsibleMailingList().add(user.email, user.full_name())
        return UserLog(user).user_updated(self.task)

    def user_activate(self):
        """Activate a user and add them to the task's project.

        Returns:
            The event string from the project log.
        """
        project = self.task.project
        user = self.task.user
        if user not in project.users:
            project.users.append(user)
        user.archived = None
        user.active = True
        UserMailingList().add(user.email, user.full_name())
        if user.acl.is_responsible:
            ResponsibleMailingList().add(user.email, user.full_name())
        return ProjectLog(project).user_activated(self.task)

    def user_assign(self):
        """Assign a user to the task's project.

        Returns:
            The event string from the project log.
        """
        project = self.task.project
        user = self.task.user
        user.archived = None
        user.active = True
        UserMailingList().add(user.email, user.full_name())
        if user not in project.users:
            project.users.append(user)
        if not self.task.author_id:
            return ProjectLog(project).user_attached(self.task)
        return ProjectLog(project).user_assigned(self.task)

    def user_delete(self):
        """Remove a user from the task's project.

        If the user has no remaining projects, they are deactivated.

        Returns:
            The event string from the project log.
        """
        project = self.task.project
        user = self.task.user
        if user in project.users:
            project.users.remove(user)
        if not user.project:
            user.active = False
        return ProjectLog(project).user_deleted(self.task)

    def responsible_assign(self):
        """Assign a new responsible person to the task's project.

        Updates ACL, mailing lists, and potentially unassigns the old
        responsible if they have no other responsibilities.

        Returns:
            The event string from the project log.
        """
        project = self.task.project
        old = project.responsible
        user = self.task.user
        if old == user:
            warning(
                f"User {user.full()} already assigned as"
                f" {project.get_name()} responsible"
            )
        user.archived = None
        user.active = True
        if not user.acl.is_responsible:
            user.acl.is_responsible = True
        project.responsible = user
        ResponsibleMailingList().subscribe(user.email, user.full_name())
        other = filter(lambda x: x.responsible == old, Project.query.all())
        if len(list(other)) < 1:
            old.acl.is_responsible = False
            ResponsibleMailingList().unsubscribe(old.email)
        if not self.task.author_id:
            return ProjectLog(project).responsible_attached(self.task)
        return ProjectLog(project).responsible_assigned(self.task)

    def upload_publickey(self):
        """Log that a public SSH key was uploaded for the task user.

        Returns:
            The event string from the user log.
        """
        user = self.task.user
        key = self.get_description()
        key_db = SSHKey.find(key, user=user)
        if not key_db:
            raise ValueError(f"SSH key {key} not found")
        key_db.installed = True
        return UserLog(user).key_uploaded(key)

    def project_create(self):
        """Activate the project after creation on the remote server.

        Returns:
            The event string from the project log.
        """
        project = self.task.project
        project.active = True
        return ProjectLog(project).created()

    def project_transform(self):
        """Apply a project transformation based on the extension request.

        Updates the project type, name, and creates new resources.

        Returns:
            The event string from the project log.
        """
        project = self.task.project
        ext = self.task.extension
        ext.done = True
        project.type = ext.transform
        project.name = f"{ext.transform}{str(ext.project.id).zfill(3)}"
        project.resources.valid = False
        project.resources = Resources(
            approve=current_user,
            valid=True,
            cpu=ext.hours,
            type=project.type,
            comment=f"Created based on transformation request ID {ext.id}",
            project=project.name,
            ttl=ext.ttl,
            treated=False,
        )
        project.active = True
        return ProjectLog(project).transformed(ext)


class BaseForm(FlaskForm):
    """Base form with a human-readable error message helper."""

    def error_message(self):
        """Convert form errors into a single human-readable string.

        Returns:
            A string with each field error on a new line, or a session
            expiration message if the CSRF token has expired.
        """
        messages = []

        for field_name, errs in self.errors.items():
            if field_name == "csrf_token":
                return "Your session has expired, please reload the page."
            field = getattr(self, field_name, None)
            label_obj = getattr(field, "label", None)
            label = getattr(label_obj, "text", field_name) if label_obj else field_name
            field_msg = ", ".join(errs)
            messages.append(f"{label}: {field_msg}")
        return "\n".join(messages)


class TaskQueue:
    """Creates task queue entries for user and project operations.

    Builds properly formatted action strings and creates Tasks records
    for remote execution.
    """

    def __init__(self):
        """Initialize a new TaskQueue entry."""
        self.task = Tasks(author=current_user, approve=current_user,
                          processed=False, done=False)
        self.u_name = None  # User login name. String
        self.p_name = None  # Project name. String

    def user(self, user_obj):
        """Set the user for the task.

        Args:
            user_obj: User model instance.

        Returns:
            The TaskQueue instance for method chaining.
        """
        self.u_name = user_obj.login
        self.task.user = user_obj
        return self

    def project(self, project_obj):
        """Set the project for the task.

        Args:
            project_obj: Project model instance.

        Returns:
            The TaskQueue instance for method chaining.
        """
        self.p_name = project_obj.get_name()
        self.task.project = project_obj
        return self

    def key_upload(self, key):
        """Queue an SSH key upload task.

        Args:
            key: SSH public key string.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no user has been set, or if the key contains
                pipe characters that would break the action-string format.
        """
        if not self.u_name:
            raise ValueError("User is  not set. Can't upload SSH key")
        if "|" in key:
            raise ValueError(
                "SSH public key contains pipe ('|') characters which are "
                "not allowed"
            )
        self.task.action = f"ssh|user|{self.u_name}|upload|{key}"
        self.task.processed = True
        return self.commit()

    def key_remove(self, key):
        """Queue an SSH key remove task.

        Args:
            key: SSH public key string.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no user has been set, or if the key contains
                pipe characters that would break the action-string format.
        """
        if not self.u_name:
            raise ValueError("User is  not set. Can't remove SSH key")
        if "|" in key:
            raise ValueError(
                "SSH public key contains pipe ('|') characters which are "
                "not allowed"
            )
        self.task.action = f"ssh|user|{self.u_name}|remove|{key}"
        self.task.processed = True
        return self.commit()

    def user_create(self, user):
        """Queue a user creation task.

        Args:
            user: TmpUser instance.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project has been set.
        """
        if not self.p_name:
            raise ValueError("Can't add a user to none existent project")
        description = user.description()
        self.task.action = (
            f"create|user|{user.login}|{self.p_name}|{description}"
        )
        return self.commit()

    def responsible_create(self, user):
        """Queue a responsible creation task.

        Args:
            user: TmpUser instance.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project has been set.
        """
        if not self.p_name:
            raise ValueError("Can't add a user to none existent project")
        description = user.description()
        self.task.action = (
            f"create|resp|{user.login}|{self.p_name}|{description}"
        )
        return self.commit()

    def user_activate(self, user):
        """Queue a user activation task.

        Args:
            user: User or TmpUser instance.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project has been set.
        """
        if not self.project:
            raise ValueError("Can't activate user for none existent project")
        description = (
            f"login: {user.login} and name: {user.name}"
            f" and surname: {user.surname} and email: {user.email}"
        )
        self.task.action = (
            f"activate|user|{user.login}|{self.p_name}|{description}"
        )
        self.task.user = user
        return self.commit()

    def user_assign(self, user):
        """Queue a user assignment task.

        Args:
            user: User instance.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project has been set.
        """
        if not self.project:
            raise ValueError("Can't assign a user to none existent project")
        login = user.login
        description = f"Assign user {login} to project {self.p_name}"
        self.task.action = (
            f"assign|user|{login}|{self.p_name}|{description}"
        )
        self.task.user = user
        return self.commit()

    def responsible_assign(self, user):
        """Queue a responsible assignment task.

        Args:
            user: User instance.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project has been set.
        """
        if not self.project:
            raise ValueError("Can't assign a new responsible to none existent"
                             " project")
        login = user.login
        description = (
            f"Assign responsible {login} to project {self.p_name}"
        )
        self.task.action = (
            f"assign|resp|{login}|{self.p_name}|{description}"
        )
        self.task.user = user
        return self.commit()

    def user_update(self, data):
        """Queue a user information update task.

        Args:
            data: Dictionary of fields to update with new values.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no user has been set.
        """
        if not self.task.user:
            raise ValueError("Can't update information of unset user")
        tmp_user = self.task.user
        login = tmp_user.login
        act = []
        for key, value in data.items():
            if hasattr(tmp_user, key):
                act.append(f"{key}: {value}")
        act = " and ".join(act)
        self.task.action = f"update|user|{login}||{act}"
        return self.commit()

    def user_remove(self, user):
        """Queue a user removal task.

        Args:
            user: User instance.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project has been set.
        """
        if not self.project:
            raise ValueError("Can't delete a user from none existent project")
        login = user.login
        description = f"Remove user {login} from project {self.p_name}"
        self.task.action = (
            f"remove|user|{login}|{self.p_name}|{description}"
        )
        self.task.user = user
        return self.commit()

    def project_create(self):
        """Queue a project creation task.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project name has been set.
        """
        if not self.p_name:
            raise ValueError("Can't create undefined project")
        ttl = self.task.project.resources.ttl
        ref = self.task.project.ref
        description = (
            f"Create new project {self.p_name}"
            f" based on request {ref.project_id()}"
            f" with CPU {self.task.project.resources.cpu}"
            f" valid until {ttl.strftime('%Y-%m-%d')}"
            f" for committee {ref.genci_committee}"
        )
        self.task.action = f"create|proj||{self.p_name}|{description}"
        return self.commit()

    def project_transform(self, ext):
        """Queue a project transformation task.

        Args:
            ext: Extend record.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project name has been set.
        """
        if not self.p_name:
            raise ValueError("Can't transform undefined project")
        if ext.extend:
            ext.hours += ext.present_total
        description = (
            f"Transform project {self.p_name}"
            f" to type {ext.transform}"
            f" with CPU {ext.hours}"
            f" valid until {ext.ttl.strftime('%Y-%m-%d')}"
            f" based on extension id: {ext.id}"
        )
        self.task.extension = ext
        self.task.action = f"transform|proj||{self.p_name}|{description}"
        return self.commit()

    def project_activate(self, ext):
        """Queue a project activation task.

        Args:
            ext: Extend record.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project name has been set.
        """
        if not self.p_name:
            raise ValueError("Can't activate undefined project")
        description = (
            f"Activate project {self.p_name}"
            f" with CPU {ext.hours}"
            f" valid until {ext.ttl.strftime('%Y-%m-%d')}"
            f" based on extension id: {ext.id}"
        )
        self.task.action = f"activate|proj||{self.p_name}|{description}"
        return self.commit()

    def project_extend(self, ext):
        """Queue a project extension task.

        Args:
            ext: Extend record.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project name has been set.
        """
        if not self.p_name:
            raise ValueError("Can't extend undefined project")
        ext.hours += ext.present_total
        description = (
            f"Extend project {self.p_name}"
            f" with CPU {ext.hours}"
            f" valid until {ext.ttl.strftime('%Y-%m-%d')}"
            f" based on extension id: {ext.id}"
        )
        self.task.extension = ext
        self.task.action = f"extend|proj||{self.p_name}|{description}"
        return self.commit()

    def project_renew(self, ext):
        """Queue a project renewal task.

        Args:
            ext: Extend record.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project name has been set.
        """
        if not self.p_name:
            raise ValueError("Can't renew undefined project")
        description = (
            f"Renew project {self.p_name}"
            f" with CPU {ext.hours}"
            f" valid until {ext.ttl.strftime('%Y-%m-%d')}"
            f" based on extension id: {ext.id}"
        )
        self.task.extension = ext
        self.task.action = f"renew|proj||{self.p_name}|{description}"
        return self.commit()

    def project_suspend(self):
        """Queue a project suspension task.

        Returns:
            The TaskQueue instance after committing.

        Raises:
            ValueError: If no project name has been set.
        """
        if not self.p_name:
            raise ValueError("Can't suspend undefined project")
        description = f"Suspending project {self.p_name}"
        self.task.action = f"suspend|proj||{self.p_name}|{description}"
        return self.commit()

    def commit(self):
        """Save the task to the database, preventing duplicate active tasks.

        If the current user is an admin, the task is auto-processed.

        Returns:
            The TaskQueue instance.

        Raises:
            ValueError: If a duplicate unprocessed task already exists.
        """
        double = Tasks().query.filter_by(
            action=self.task.action, done=False
        ).first()
        if double:
            raise ValueError(f"Same previous task found ID: {double.id}")
        if "admin" in current_user.permissions():
            self.task.processed = True
        db.session.add(self.task)
        db.session.commit()
        return self
