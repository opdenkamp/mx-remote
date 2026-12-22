######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################

"""
mx_remote - Python 3 library for interfacing with MX Remote compatible devices.

Provides device discovery, video/audio routing, volume control, remote control
key passthrough, OneIP streaming, and multiviewer control over a local
network using UDP multicast or broadcast.

Main entry point:
    >>> import mx_remote
    >>> mx = mx_remote.Remote()
    >>> await mx.start_async()

Key classes:
    Remote          Main component that manages network connections and device registry.
    DeviceBase      A discovered device on the network (matrix, OneIP unit, amplifier).
    BayBase         A single input or output port on a device.
    MxrCallbacks    Subclass to receive notifications on state changes.

See README.md for full usage documentation.
"""

from .remote.Remote import Remote
from .remote.Proxy import ProxyConfig, ProxyKeyPair, proxy_fingerprint
from .remote.Auth import AuthFrame, AuthJoin, AuthNotConfigured, AuthPeer, AuthResend, AuthStatus, CarryPage, KeyControllerState
from .remote.Preview import OneIPPreview, OneIPPreviewFrame, OneIPPreviewState
from .remote.PrivacyAnnounce import PRIVACY_INTERVAL, privacy_refusal
from .remote.Unit import (MeshMembership, OneIPStreamsKind, OneIPStreamsRequest, OneIPUnit, OneIPUnitAudio,
                          OneIPUnitInput, OneIPUnitOutput, OneIPUnitRoute, OneIPUnitSignal, OneIPUnitStream,
                          OneIPUnitStreams, OneIPUnitVideo, unit_refusal)
from .proto.RtpJpeg import JpegFrame, RtpJpegAssembler
from .auth.store import AuthMode, AuthStore, FileAuthStore
from .auth.claim import ClaimCode, PairFlags, PairingCode, PairingKind, PairKey, PasswordSalt
from .auth.login import MeshLogin
from .auth.preview import PreviewCipher, StreamKey
from .Interface import *
from .const import VERSION
from .proto.Constants import MXR_PROTOCOL_VERSION, RCKey, RCAction, RCType
from .main import mxr_console, mxr_main, proto_parser
# The V2IP spelling of a name here, from before the rename to OneIP.
from .deprecated import module_getattr as _module_getattr
# Installed through globals() so the generated stubs carry no __getattr__, which
# would make a type checker read every unknown name as Any instead of reporting
# it; to a type checker the old names do not exist.
globals()['__getattr__'] = _module_getattr(__name__, globals())
