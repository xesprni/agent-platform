"""人工认证状态：秘密摘要、固定会话截止和原子单次消费由应用服务维护。"""

from datetime import datetime, timedelta

from sqlalchemy import JSON, Boolean, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from agent_platform.bootstrap.database import Base, new_id, utcnow
from agent_platform.bootstrap.identifiers import PublicUUID, internal_id_type
from agent_platform.modules.identity.session_contracts import AuthLimits, AuthMethod, SessionAccess


class SessionEntity:
    """可公开认证资源使用独立 UUID，关联只使用数字键。"""

    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    uid: Mapped[str] = mapped_column(
        PublicUUID(), default=new_id, unique=True, comment="稳定公开UUID"
    )
    tenant_id: Mapped[str] = mapped_column(String(64), comment="可信租户命名空间")
    identity_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "identity.id"},
        index=True,
        comment="所属身份内部键",
    )


_TABLE = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin"}


class AuthSession(SessionEntity, Base):
    """首次登录固定截止；刷新与活动不得延长或提高认证等级。"""

    __tablename__ = "auth_session"
    __table_args__ = (
        Index("ix_auth_session_owner_expiry", "tenant_id", "identity_id", "expires_at"),
        {**_TABLE, "comment": "人工持久会话"},
    )
    credential_epoch: Mapped[int] = mapped_column(Integer, comment="接受时凭据版本")
    auth_time: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="最近实际认证时间UTC")
    auth_methods: Mapped[list[str]] = mapped_column(JSON, comment="实际完成的认证方式")
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="首次登录UTC"
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=utcnow, comment="最近活动UTC，不延长期限"
    )
    expires_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="固定绝对截止UTC")
    revoked_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="撤销时间UTC")
    user_agent: Mapped[str | None] = mapped_column(String(256), comment="有界客户端描述")
    ip: Mapped[str | None] = mapped_column(String(64), comment="直连来源，不信任任意转发头")

    @property
    def is_local_password(self) -> bool:
        """只认本地密码登录专用标记，历史密码会话需重新登录才能取得此身份。"""
        return self.auth_methods == [AuthMethod.LOCAL_PASSWORD]

    @property
    def requires_login_mfa(self) -> bool:
        """仅显式本机密码会话免于登录 MFA，角色不参与判断。"""
        return not self.is_local_password

    def permits_login_mode(self, *, local_dev_skip_mfa: bool) -> bool:
        """旧管理员密码会话没有本机标记，所有部署均须重新登录。保留历史认证记录。"""
        if AuthMethod.ADMIN_PASSWORD in self.auth_methods:
            return False
        if AuthMethod.LOCAL_PASSWORD in self.auth_methods:
            return self.is_local_password and local_dev_skip_mfa
        return True

    @property
    def _has_second_factor(self) -> bool:
        return AuthMethod.PASSWORD in self.auth_methods and bool(
            {AuthMethod.TOTP, AuthMethod.RECOVERY_CODE}.intersection(self.auth_methods)
        )

    def access_level(self, *, factor_enabled: bool, local_dev_skip_mfa: bool) -> SessionAccess:
        """按部署、已验证的方式及当前因子状态判定所有人工账号的访问范围。"""
        if not self.permits_login_mode(local_dev_skip_mfa=local_dev_skip_mfa):
            return SessionAccess.INVALID
        if self.is_local_password:
            return SessionAccess.FULL
        if self._has_second_factor and factor_enabled:
            return SessionAccess.FULL
        if self.auth_methods == [AuthMethod.PASSWORD] and not factor_enabled:
            return SessionAccess.ENROLLMENT
        return SessionAccess.INVALID

    @property
    def effective_expires_at(self) -> datetime:
        """旧版密码会话可能有更长的存储期限，绑定窗口仍从首次登录起算。"""
        if (
            self.auth_methods == [AuthMethod.ADMIN_PASSWORD]
            or self.is_local_password
            or self._has_second_factor
        ):
            return self.expires_at
        enrollment_deadline = self.created_at + timedelta(seconds=AuthLimits.CHALLENGE_SECONDS)
        return min(self.expires_at, enrollment_deadline)


class RefreshCredential(Base):
    """每代只存摘要；重放撤销全会话，响应丢失不能重取明文。"""

    __tablename__ = "refresh_credential"
    __table_args__ = (
        UniqueConstraint("session_id", "generation"),
        {**_TABLE, "comment": "单次刷新凭据"},
    )
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    session_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "auth_session.id"},
        index=True,
        comment="所属会话内部键",
    )
    generation: Mapped[int] = mapped_column(Integer, comment="单调轮换代数")
    token_hash: Mapped[str] = mapped_column(
        String(64), unique=True, comment="高熵刷新凭据SHA256摘要"
    )
    issued_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="签发UTC")
    expires_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="继承首次登录固定截止UTC")
    consumed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="单次消费UTC")


class IdentityChallenge(SessionEntity, Base):
    """限定用途凭据；消费和账户修改必须同事务，失败次数也须提交。"""

    __tablename__ = "identity_challenge"
    __table_args__ = (
        Index("ix_identity_challenge_expiry", "expires_at"),
        {**_TABLE, "comment": "限定用途身份挑战"},
    )
    purpose: Mapped[str] = mapped_column(String(32), comment="封闭的挑战用途")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, comment="随机挑战SHA256摘要")
    credential_epoch: Mapped[int] = mapped_column(Integer, comment="签发时凭据版本")
    expires_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="截止UTC")
    remaining_attempts: Mapped[int] = mapped_column(Integer, default=3, comment="剩余验证次数")
    consumed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="消费或废止UTC")


class MfaFactor(SessionEntity, Base):
    """每个身份一个TOTP因子；锁内消费时间步防止并发重用。"""

    __tablename__ = "mfa_factor"
    __table_args__ = (
        UniqueConstraint("identity_id"),
        {**_TABLE, "comment": "本人确认的自愿MFA因子"},
    )
    encrypted_secret: Mapped[str] = mapped_column(Text, comment="受控Fernet加密TOTP秘密")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, comment="本人确认后才启用")
    last_used_step: Mapped[int] = mapped_column(
        Integer, default=-1, comment="已消费的最大TOTP时间步"
    )


class FactorRecoveryCode(Base):
    """恢复码只存摘要，每个码最多一次消费。"""

    __tablename__ = "factor_recovery_code"
    __table_args__ = {**_TABLE, "comment": "单次MFA恢复码"}
    id: Mapped[int] = mapped_column(
        internal_id_type(), primary_key=True, autoincrement=True, comment="内部物理行键"
    )
    factor_id: Mapped[int] = mapped_column(
        internal_id_type(),
        info={"reference": "mfa_factor.id"},
        index=True,
        comment="所属因子内部键",
    )
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, comment="随机恢复码SHA256摘要")
    consumed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="消费UTC")


class MfaEnrollment(SessionEntity, Base):
    """未确认绑定不改变认证要求；绑定仅归当前会话。"""

    __tablename__ = "mfa_enrollment"
    __table_args__ = {**_TABLE, "comment": "待确认MFA绑定"}
    session_id: Mapped[int] = mapped_column(
        internal_id_type(),
        index=True,
        info={"reference": "auth_session.id"},
        comment="发起会话内部键",
    )
    encrypted_secret: Mapped[str] = mapped_column(Text, comment="受控加密待确认秘密")
    credential_epoch: Mapped[int] = mapped_column(Integer, comment="发起时凭据版本")
    expires_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), comment="绑定截止UTC")
    remaining_attempts: Mapped[int] = mapped_column(Integer, default=3, comment="剩余确认次数")
    consumed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6), comment="确认或废止UTC")


class AuthThrottle(Base):
    """跨进程共享的固定窗口预算；键只保存租户及来源/账号摘要。"""

    __tablename__ = "auth_throttle"
    __table_args__ = {**_TABLE, "comment": "共享认证窗口预算"}
    bucket_hash: Mapped[str] = mapped_column(String(64), primary_key=True, comment="入口和主体摘要")
    window_start: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), index=True, comment="当前窗口起点UTC"
    )
    attempts: Mapped[int] = mapped_column(Integer, comment="当前窗口已预留次数")
