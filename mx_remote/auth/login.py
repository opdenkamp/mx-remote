######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Logging in to a paired unit's HTTP API with the pair key.'''

from .crypto import ct_eq, login_key, login_proof

class MeshLogin:
    '''What a controller needs to log in to a paired unit's HTTP API, without
    the HTTP side holding the pair key.

    The unit hands out a 16-byte nonce from GET /account/challenge; the
    controller picks a random 16-byte cnonce, posts both with proof() to
    POST /account/meshlogin, and checks the server_proof it gets back with
    verify() before it trusts the token.'''

    def __init__(self, pair_key:bytes) -> None:
        self._login = login_key(bytes(pair_key))

    def proof(self, nonce:bytes, cnonce:bytes) -> bytes:
        '''The controller's proof for nonce and cnonce.'''
        return login_proof(self._login, True, _nonce(nonce), _nonce(cnonce))

    def verify(self, nonce:bytes, cnonce:bytes, server_proof:bytes) -> bool:
        '''Whether server_proof is the unit's proof for nonce and cnonce,
        which only a unit holding the same pair key can give. Compared in
        constant time.'''
        return ct_eq(login_proof(self._login, False, _nonce(nonce), _nonce(cnonce)), server_proof)

    def __repr__(self) -> str:
        return 'MeshLogin(..)'

def _nonce(value:bytes) -> bytes:
    value = bytes(value)
    if (len(value) != 16):
        raise ValueError('a mesh login nonce is 16 bytes')
    return value
