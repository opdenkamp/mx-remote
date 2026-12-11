######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################

"""
Network and version constants for mx_remote.

Default communication modes:
    Multicast: 224.8.8.8:8812 (default)
    Broadcast: <interface broadcast address>:8811
"""
import os

VERSION = '14.15.0'
__version__ = VERSION

MX_BCAST_UDP_PORT = 8811
"""UDP port used in broadcast mode."""

MX_MCAST_UDP_IP = '224.8.8.8'
"""Multicast group IP address for device discovery (default)."""

MX_MCAST_UDP_PORT = 8812
"""UDP port used in multicast mode (default)."""

MXR_HELLO_INTERVAL_MIN = 2.5
"""Shortest gap between hello announcements, in seconds (firmware ``hello_timeout`` minimum)."""

MXR_HELLO_INTERVAL_RAND = 2.5
"""Random spread added to each hello interval, in seconds.

Mirrors ``rand_timeout_init(&mxr_class->hello_timeout, 2500, 2500)``: the delay is
re-drawn after every hello that is sent, so devices announcing on the same mesh do
not converge into synchronised bursts.
"""

MXR_CONFIG_TIMEOUT = 15
"""How long a device is given to finish describing itself, in seconds.

Past this a device is reported as fully described without its link
configuration, and keeps being asked for the rest. It never stands in for the
bay configuration - see ``Device.has_bays``.
"""

V2IP_UDP_PORT_VIDEO = 50020
"""Default destination UDP port for a OneIP video stream (firmware ``V2IP_UDP_PORT_VIDEO``)."""

V2IP_UDP_PORT_ANC = 50021
"""Default destination UDP port for a OneIP ancillary stream (firmware ``V2IP_UDP_PORT_ANC``)."""

V2IP_UDP_PORT_AUDIO = 50022
"""Default destination UDP port for a OneIP audio stream (firmware ``V2IP_UDP_PORT_AUDIO``)."""

V2IP_UDP_PORT_AES67 = 5004
"""Destination UDP port of a OneIP audio stream while its unit's AES67 flow is
on: the RTP port AES67 receivers listen on by default (firmware
``V2IP_UDP_PORT_AES67``)."""

BASE_PATH = os.path.dirname(__file__)
