#!/usr/bin/env python3
"""Reject additions of work-number identities; retain existing debt in place."""

import argparse
import base64
import hashlib
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys


LEGACY_POLICY_PATH = 'site/ci/work-prefix-exceptions.json'
POLICY_PATH = 'scripts/ci/work-prefix-exceptions.json'
# Exact relocation of the already-reviewed manifest, with identical bytes.
APPROVED_POLICY_RELOCATION_DIGEST = '229b5d380ec940381225743c44478bbb9c30a09c176687ebcfec1c7de2cedb4d'
# OWNER-approved exact manifest transition. This code must be trusted on the
# target branch before installation; a policy edit cannot add its own pin.
APPROVED_POLICY_TRANSITIONS = {
    'e942778d7d0158a901ef8ff687b5623c2ec4772aa28782ce6f8c7d1cd9368755':
        'fc0301ea4ae8b0d843da9540341a87543b32e022a40e7671bb23608708d027ec',
    '3c8efd0489747d5212514bdc803477e83e0b7eb55aae19c0ca6151b1abcff37b':
        'e942778d7d0158a901ef8ff687b5623c2ec4772aa28782ce6f8c7d1cd9368755',
    '78048466bfa73a2b8df22e97394396c4699e8f50f7f00c7412d2ca5368504352':
        '3c8efd0489747d5212514bdc803477e83e0b7eb55aae19c0ca6151b1abcff37b',
    'b557e88cf042cb040d754b7f4fb40c2f6ff29551e1cae34e559670c21a63f5df':
        '78048466bfa73a2b8df22e97394396c4699e8f50f7f00c7412d2ca5368504352',
    '1703e0dd46dde7b6457869f86307404ceddfcb6b0bc74a57563ba60960d4104a':
        'b557e88cf042cb040d754b7f4fb40c2f6ff29551e1cae34e559670c21a63f5df',
    'ab3c72fc1e16236c2d15423ff76bf6dd0c17b52e013b17bd9fc4ef5e07ab24ae':
        '1703e0dd46dde7b6457869f86307404ceddfcb6b0bc74a57563ba60960d4104a',
    'fe8d5cba693a5108b9bfe9d4083ff7f7d544327da4ceb4fef739057a6536e203':
        'ab3c72fc1e16236c2d15423ff76bf6dd0c17b52e013b17bd9fc4ef5e07ab24ae',
    'e5eac90f90871aff372e9f7ff678b13237cbf3d6562352bbe197f5cbb07e45cb':
        'fe8d5cba693a5108b9bfe9d4083ff7f7d544327da4ceb4fef739057a6536e203',
    '343b97f11de4ea00e60de02442f8a449a03178ee9aa8ccd6d90bba40e43dd9d4':
        'e5eac90f90871aff372e9f7ff678b13237cbf3d6562352bbe197f5cbb07e45cb',
    '229b5d380ec940381225743c44478bbb9c30a09c176687ebcfec1c7de2cedb4d':
        '343b97f11de4ea00e60de02442f8a449a03178ee9aa8ccd6d90bba40e43dd9d4',
    '5e3d98a3a5d78821e522ecb0bbe383dc831d5cd8c23ef15d80a38449a9e0e646':
        '01193a64c0f312b6b8932359664cbbe3880c0f4dd388fe6af2fa54d04fac70d3',
    '01193a64c0f312b6b8932359664cbbe3880c0f4dd388fe6af2fa54d04fac70d3':
        '5341b4fe05774e77c6079227c91f325c0196c09e801756f56f2e24e533c50a67',
    '5341b4fe05774e77c6079227c91f325c0196c09e801756f56f2e24e533c50a67':
        '184f7e88354e23527fb11b76721e3e8754cc02ec3924535abe05ffa013a5e718',
    '184f7e88354e23527fb11b76721e3e8754cc02ec3924535abe05ffa013a5e718':
        '229b5d380ec940381225743c44478bbb9c30a09c176687ebcfec1c7de2cedb4d',
    '67a6510c74031e83f19e7940543537117ff135c0e4bcac23986ef8f890bff09f':
        'b1e44354e07b7e508c34c769c33f1d0924c96fde9a5adac9caf00a50b6057b63',
    'b1e44354e07b7e508c34c769c33f1d0924c96fde9a5adac9caf00a50b6057b63':
        '5e3d98a3a5d78821e522ecb0bbe383dc831d5cd8c23ef15d80a38449a9e0e646',
}

# Exact OWNER-approved MOVE evidence; each pin binds old path, new path,
# mode, object kind and blob. Archive report 00418 contains the full rows.
# A candidate cannot extend these pins or carry modified bytes under a MOVE.
APPROVED_MOVE_PINS = frozenset({
    '002bc5561b701cad08a02b554408794eeec0cd2dc30b92a5183769d39415df74',
    '0099903df5f6b1ff2608386fb6e8ece6abf5d38fd8926446d1f62ec95b28bc5a',
    '028aa8e29f4056cdca1faff21c9635d0caeb9bc384ae5bec6d482d18cf944081',
    '0322e4c3657437081204a1d0e73f8238f64109a3686f0aea587ad2b1947f2229',
    '0366f83df8d5f5bf093c19198232e58a78b31efb6f577f19290a1ca697450434',
    '08fa6dce42b4eb661653abcddffb8eb4b8c0ffc1e5f00adbe95d93f65cfc41d6',
    '090f8db13031f56836dddec0eca5a9f3c2b180101f4c394e92c2548e95741556',
    '0a3f4f42e03e23311d818045a2cdff764803e615afec47ae23b07645b7c5124f',
    '0aeb8b8d107d543ba19c305b8f3c01958c35bd8dec1034640b528ba8cc735805',
    '0af35601def642b76a52d5ed95eaa7a7d4901f53eab902c63017dfdec6fbfdb3',
    '0b8599a6ccfe3b1d5465bc5707a54db60299efc37b145e06eccbdb6578d64c28',
    '0c0306987c42d30df4aaaa3290817f06b72deec95fae254b5d7ff1a887ff3c09',
    '0e9d9298d823afea0d1d8e514668b3edd5ecce0c90ce792bdb7f751264c25757',
    '128d5e9e6166b71b23756cdc2a8e75f2d610ae642b2810950fe6f71596f4790b',
    '136dc25400c6647d476d8956fb30d31c318d151827fc1a8460d1d33997f14a9b',
    '1528dbd7a7d8f4bdfb4093d73d68dc772bd3f04710f3f1a1911e66ac6ce92cce',
    '15ed44b98025f57b67c59e480b1b29e11659e2c21151e2ffa4e1ca9f3be4d3d5',
    '15f3493a234cea7eaf37ef96a308cfb0eb6620b7751ca58298643f07f8c138c4',
    '1600b567f3dcf057766854dacc1b0c1324e83bb87695f8b2314bc40bc3ab202e',
    '17779db211f826f76657bfa512a1d4270988390e198e76cd3b0859b94ae0afb1',
    '18e41d9e9e12ed564b8b915a1876a52412bc0ee93ab715cded6dfc53db32ed08',
    '1ad5f6b63f903eac79e06e452ac2d41e77e3a111f5d73544c092a1f3aa6b8360',
    '1c0082d6f434aa661c2d4cd4b0f3884ac6450d76ff15147f0a8e604f859ff669',
    '1c42a3435758da8e4bdfb1cbafc2ee0c3063ed26e15871f2fdccaf4252349e56',
    '1c51c2fe166b8b8ec683d29c8e0b8781149b0941e2988720db222c48cde29c03',
    '1ddfc37b8d37a276e3545d391bd24bdd617567a4b0cdfe0def475664746dcc6c',
    '1e19dfb62d151f73bdaf81f3743b09bd264b0ab4e671016caa7e0c930dcbaec4',
    '1ea485a6f08492b0475c8bf84c0e29bb911e17202193bdca449fef6d74c6291d',
    '208324f3f838f0e77d1a116c38567a2e720d880b0c3620667305a11fe788ca16',
    '20a3295dd316fbd7f3e85da154f6a7955014889fb219fe18f1e79bc106191edd',
    '220254c9e50b94adcce1ec124a8f312b0603b31a5b82cd80c33dc0da69560ef9',
    '256fe11fedabc2e72bdecc895b6b66395510535192eb4e8b4a3e61d5cd365bba',
    '2590f86beeaafe76136aa81d6758f825ded5aa55dfec59a221619eef4099b895',
    '273b11a1e257cf0506521932e54a6653872403fc761002962fa02f96cb97b708',
    '28314b2429fc793ce3a47afc904e091edc4ba486f6fdefb868d67894e46b6c61',
    '287e0d1220858afc47b32861020e7165ec6d6af91ddf919ec3429ccd3a8f1a02',
    '28e13c82d91e199025377522d6f18617481c69b30dc14aac807b1e243b5d4695',
    '2ab9c5b5dfd693c1fe6bd2deb076af590d93c1c8410ec6852e3b2f1941f3e838',
    '2bceb976a23d6c06ada130248543127e7382f67f5d4b4c817d7a19e6a0e43113',
    '2c85803077958965eb7a0429e04c6849940815085738059f8cf410a36241c8e5',
    '2d536527d84128bef98412a53aff2c6c9f9471f6cb5e42bb9890a63cd7e85a9c',
    '2d7987c3a8bb853a6b994680f71b61ad7acddd3a9325e6753cdcfdd8c7d99144',
    '2da2e1c0c1c60490c98afe91f2c7acb81536f72f95c3d024de94557818da5ac1',
    '2dfe2e22a26863e3ade4b17fec960140201ece6b3d34306f2502ab9fb356fd96',
    '2e37ef2b385ce770829ec1bb90afc643e7853d1902dfd2546ccc67953cd09e9e',
    '2f1b06423b6cf8d8b805d9f58e488a1d7c84a324f2a6aeea3f1ed6dfe40d35ab',
    '2fbba261a42c31804ff62541e1709056c1d4f88b713c697f9d8b5a8b4f6864ea',
    '3222de48460d3845423f71a73711f1d6d61dc5b1cab0e0738a7ee6c0445d092d',
    '3516e7f5f7adc53ebaf829b90aba918cd268128041db5acc2cb1b7fbf8707d63',
    '362712da4bf33f09bd31d6cae7a15485af52395d2cbe10425d2a8748e736e1d7',
    '36383095bd94f330459670a6b8d60799df387279be0c9f6ddf71b5f627e7dc1a',
    '388bd7bad15bbf73d0f1a8eb750dcba69063a333f2a4e8cafd02690996c1a42c',
    '391dbb0cb47ac679b3687268e1e2d18b69857d93230f102c3793e149feadd1d5',
    '3944b40cea2e59ef6ebb66a0a4b652436de323ad3b546c2cd94d26594578f0fe',
    '39a344864a585ec106abd463964a64720465c4bea6cae116578b7e13b386ce77',
    '3adeb1f6e136006f2f6a9ba0b6d8b37ffd01af62e9fd6a2af3bae58f9adeb5e6',
    '3c0eea1f57183d9f6353f2a3143d11c9ac2ed495fec3e6537c7282da235eb136',
    '3d226887d5a452c7e5ab268eb0b942f91c1475ac1219188ec015c7977f1ccddb',
    '3dca1e7d59a850b9bad4559aaa92ca2f1574f353da3044a667e1af3bd7920182',
    '3f41260975c3e7a34f1516a7fc5c3becd9778baf04af9dbc8188427f4d212091',
    '3f697eb8da09518d71d6312d9544982a0417222f4c38f7e75f20c9c89b2220b8',
    '3faafaf0aef2deee31ed7f9f10fe18096fc8438223d7f83016cf09fd66fd9711',
    '3fae6a0fc9e65aa65ef898e4e10924a0679a858febe97e36ed39e77b716f9c8b',
    '408809266b7c00f80c419181c2df33b72445d98b95b48484c7931939bff3d8c0',
    '41103d9b6a4fab4f7afd4eb6a8d6df944c538b3e3e2370e5c6d4a1b8c1ed8165',
    '4133b45c10e511d5f8b6248c87589332e9afedc3fa4073bc644b6f1052759c28',
    '4158095e856dbd0c43d8187eeb6879e1fb8ec813c5a97b22e666ed06b32309fc',
    '41814b24b3deb3e7de289413e2320394dceb9a2f745fd51c565ec8d0651aa379',
    '42ff88de6de6f0abf10b1a325df5f610961d3e9f74298d9a73cc9628fdec3f70',
    '45edbea7dcb674a7abd48043042135b2b81459e6015e25df39923dd54cc9955e',
    '470cb785b5515f6099ccb6dc7c51f40165be28acc1e725734f1d40ff974b3aa4',
    '4806b3e69426cf7921a92e0fb786cb5172f505c1b09af1a80203d1237a66fec5',
    '485c690fbd9a9ad030ce39818a582fd5f85ac81efeac1e17e1bd7d2c04e5fa80',
    '48ce4aa0cb75d5f21804d18c2c3afe31da5a64b1624422c21266e0cc82e3acae',
    '48d801455d74f8f27a984f30b3e4abc5ec5194a2ac80075ff267529fb821ee4a',
    '4b1c202171a70798c0dbc256339d8aff732115053d66dee13f42060e753e26f6',
    '4bc5e7d939db168952245caea9d857b536708946cce2e36a2a61ade021b11845',
    '4d9ddbeed2b20a56de61184711106fc9ee61cb7753f7ff45f41d07e456ae625c',
    '4ef3305d6620eec4af4213e10d4b2756ca54e7270764417ce547d686a2bc92e2',
    '50cecdec552805dee3fe94e9c68b3a461a27bdf099f736a51a44932538fb51c5',
    '51f3afdc5e360905310ad2df2ad865a6c0097cfcf06104d71807219562509050',
    '542ac299771844bbab7171609ada3c3194e965ffe14d8c9e64345341da69976e',
    '560d1b4fb7737900fed9315504a3db4de54a4601137f591662e672d6c99439a1',
    '56188ba07ac8a72ead86c7400223aa82f20b9c9d427332581cbdc7b0a43258b5',
    '5676feff763313a29d39a2092fda8504d86402f8a21257e7b319a77e45aca291',
    '56c43a6e126311dbe1c5c5989f54d1794a3298ade8c238e331518a7959bb999e',
    '589a77652692dc90e6a18e5ecc790944790eaa51a8efb67fae5fd1fcfe3d6af5',
    '58c0ba09caa2169952ad03b884ef0bc238efb489166175bdf822d214a4087c2d',
    '5993872be1359ba1e368e24716d4d26d0e192318fe5a6f2b5c7eff0166bcda43',
    '5a350e77026b6695d5ee2f34396100a4a4ea3208ba525c2b8a384d21b21cb65a',
    '5aaf9944abaddba09c58a6508e69d796c79322a408b64ffe705fc2fb7122eb52',
    '5b7d0c6a53aac940b5056f866e286dc09e2a0258fc3fb8f6785765c0fb28770c',
    '5bdb26f707afe84bbc69c842a360abba4408fb3a81217d08e6256de0188873e5',
    '5c6ad4ffeb61ca7e63269d8e90355c7307394cc3620b3037505e1e8fad0fa16f',
    '5d37d5932c71dc508b3920df88050802a960c2898fa55bceeaa2b35dc9bb4912',
    '5ea4fbdb87400c372fad865b433242676cf11d4b22d2e50d18aeb816a3694434',
    '5ff650add88ab7b804c166ccefd018dae0031f79c86886d4abf9df1a7c308a05',
    '60997dc4d1bb23949618ef736a0d9e62cd5ef2c8f3fc414dd6d7df37496f843a',
    '622d02cf58582fba847216baa30073c7c2e6500811088f0eda492202f9d5d81e',
    '63420f4dd68024b27898581340fa533ad1d02fdb176f9ab7f2a54de134b017b6',
    '63960f859b7db374d9fc82903cc0fd646962d957bcb0d3d38ff6da2d2525b86a',
    '6412d5ead5c18f0e43ad108f395a5eaa2e5637aa3fcfc7cc5f33c4a445507bfc',
    '641ec65f253c008a5923f8f39b3970c9cb9a1811c4ba299f13785c299cdbcf5f',
    '6481c44e2c98f649b7a0b50b2bc5f49ac99d5477829902f3b1ca32f0c0e6de91',
    '64af1b6659bfba4f1d88c6fadd708aab9e8328397f2e55e1fd13da551edcf515',
    '675eda281ce70a8e1354d631a7baf26b0b1268a1c65e350333c300ee6867e272',
    '6a5b3c9c83b3c2f018132b299a89f9047f2c6ef8eb250026995f1f7357aba8c4',
    '6c951b4ded790536465c6f026831e808e403506dac37722e6f6f3c85defd1b10',
    '6cf6247de45b83e9097352c0ed349292bcebb8fd6c0145a4165034984e88512d',
    '6d1db6209f79d2e21645cac834d895d9e7f35521a8bd19808c35e27bde64912e',
    '6f5876dd788b761d8f552625f149adf21c14bc97af0f39037c7b497a192bdd14',
    '7052f993a9a686cda16082c08c4bc1bc841c2fd24e6c3f42b673b81c9daef8c5',
    '706d7f86f5194a52e40d596c58c5b499f419cd7857ee4679f0774dd8c8ac9c04',
    '70f43ca8e5da1a4d23399ea635b889043bd2e0ee247d04cebdbdd5953ef81966',
    '712c4fa2c95e3a43d22ddc48a9109c10d19305a2711e2a1c48962209ef8f401d',
    '7134b128fa298f9571f2219707c7e2ff323ecaaec3d2c536a44d4f8ce5ba3d10',
    '72908b633ad5874a68db9b02aee05ca81e59ec9ad575db57fd952f186f79ac18',
    '736315ffe73ec51df24f7e0f1c9f01913ae4c6b312cd52b2402f3ee7d4d57fb3',
    '73bd20540a3810cc6faa38731dcae956fb7387963d6b3d953b0d469916b698f2',
    '75bfe36f506420d44cfd33f9fae9354da2839e220cbf5dc284ae6fdc521ec9c0',
    '77475207f4c769f28d3f2daf28143706b8c7929328c1f8c35c6b2ceb5ed58552',
    '7784abffec72126fae5766246c380b8b9bba6ddb9353bdcb45951192722c4c51',
    '7795866965df3734fad38fd5c9a3522bdff6154f945ea6bd087a9c284ec5d0f5',
    '77d7a1caf0a81ed24aedb3c6cca2a1902a954610b7387260e8ea2362e200f55a',
    '7b82c836140b3ba59b3f0a56afd63c302aaec5d294832861b130753f642cdd1f',
    '7d5a90d97d45425fd6aaa415abfe947cf96757c2c5df0a1bc7a338c07bcf026a',
    '7df9f886378574b60cb77d3e3148dea061a0151cf2d021854357ba3c61e7bb99',
    '7e20cd1b0b4d9153c33d6bb4401bf8baa467ea536ca9809f82a37cd591320676',
    '7f35598cdc384a95fa30d67b80ee776e3a142db97968b99eb83ae4a8a3c6e5ea',
    '8054f3e7afc38ba540886e60e60cf98334fab1da8c991acafbd857307fc9676f',
    '80b1b99dbf8b9dc4e24d093d437c2741494f566471b4cae11ff120255952a8e9',
    '810fa55eeaf3b51e400ebbdd61b12bd18f8a05a7461e8ae4209bb298551c7339',
    '81122ca9c78b1b88052789fee8b5d06c5fccc266699a0f75130de22f22252619',
    '81aae28adac8c24940e08be85fabaeec601c6f41e0b3aeeff89f2897b07b74d7',
    '82cef0362b94e00069ebded099e10874af899bc8059254ca49f9988fe62aa1f2',
    '82f82fd9272bf6a2bd7557067d86028fb7f91ccea71c6572480d849ba0910a67',
    '87334ff9e15b906beab6bedb3b735d1482f863542d973faa8a48e697a5cdce63',
    '87c61d4279aac6969c87b5b9d65bbdf54ee4aabdd059fb67d9565a5e4c902ad9',
    '8954608aa1ce052b3ebdb01fb4c73d6835a2811484d507be9a0d13d78001ff86',
    '89daff7b3010d0759ce5ebed890c7ceaef700d26cc06afc9ebcd1f85c6a1bb04',
    '8d89f05e46d577f6b91c6370aaa992b22e880e4a35712ce915494b81f5e52228',
    '8de52a55fe4f2946f8a7fd301ef57d80eced0bc166feff88a8427d4a514c956f',
    '8dfe4e09d4ed6e6a690a7b88a86aa96c66f30450b6c9c3ce80a7c74edaf8ae2e',
    '90382e193c56460db2896ef1aa1911c90ac9b0e9d79903cfa97c97141b5f8548',
    '908452114533c93ea13107fb16e9d7a5743104bb1c37da93a3944797ea89cdc4',
    '926e6c9a6c90f0cf02c500fcc900dbd35b45a638067a699a8cf5dcd4eaf390c2',
    '92a643a962a334400d833b365a27825870477dda65563b917a51bf64be611a8f',
    '9482fba708e6df31849aa720f17478d9db542164eee11ff7018ae1340aa842e6',
    '95ca0e7fdec947bc3d38612a0fc4a58ef684154b44fec97b128ced73a73e4ed0',
    '96b75a14f46dd2e1faaf30a10e3ee23649f5ac4526f1b9aef110e95abb83355a',
    '977e13b072ebddf820009d9eea8586d9b01fdc6056e6198b353ab295ac5fe735',
    '98a19bfc71286b44ae381877198bb5c4498d90e4f6ae2360eed1d3f2eede0e27',
    '98b70e27df2c9444bd708bb6974ffb00be09721e55bd507aa6105c838f5bbe32',
    '98d4738bd24d764f0eeeee08bda56d30648fc82e8063bf57334dae027f0e8ef2',
    '9a1b29b8d54f23d946c000e1613d04ba1700a08d67fb9f308529c9331a49e609',
    '9e921d6f23e0ef01b8c4ea2c5e6ae704554c716720233368cfb5ce92bcbf8873',
    'a00a9f0720a74e0d40110dbfd30fbf0b4ab172d5f449cbd2ae296f7b267c0da5',
    'a5f5f3a337f5c7957a010155c2138e8fdae8940bd171803efd4bc4a2a6d04075',
    'a886beef711e1a949955eecff8d84685289a79e015da8c3c3aaf70ea2c6829d6',
    'a8f1d1a8d4a81c1f01792338d750a2228e7ac174e17b2ff1b0d1b0635dec0ec8',
    'a99e594907cdfb05351e789c8e4e672afafcfafafb16550e1c7266deceedc5f4',
    'aa2e16057f824311c3908ffcfe2c5f2f9678aec5ae96b2a6364ea4358aa56241',
    'aaa6fac7c842f2460870c31bf327f053b5175231ada1085df523e59bba0ceaa6',
    'abaf7e9ab9f248ab5e33cf835485eaf43b0baa4fddd6a2f8ffe42aaa84de2ba6',
    'ad06b40a378afb7e07a84276626697a079e81d22812b249d69fb720327a82665',
    'ae609aafaaa4f3f2c41e1fcb548879e8d636dad2dd143b026046d6172578a4c8',
    'aeae60acd7b75bd60477c52781ee1613376c0f55f186d31ab5433f7de054ee8a',
    'aefcf8081aed09f78db7979e7e09e77d8aa71ae3e77efb983501652019349eae',
    'af61a1aff8fa9cdadb7481a38ba1da510fdfb326f773859c51bc0ae79d34cccf',
    'af9f6c112418af7a8bc57eb368d2c0b233d4a1c0357ec575a7abe94510be807f',
    'afe31f73cee36016515cbfc5123e2eb6dcbed1cb1b61b58381e637b110978576',
    'b03ae3320312f7f8ff179ee2a6cf33ead65884c69e214e0ee721bb3e84fb249c',
    'b3a8715e763069ee3451bc4eec90b6e1dec32a7f4465955b5de28a31b14013a2',
    'b40f96087f52cac5dfd7ffd310f430c48d951eabd2561c660975929bf33f8036',
    'b41d9ed90d4d54283fac229588a20f9d014e6f764f00d9692dccb906fdf80780',
    'b635b3ad179f68efa6f3cac13bf4d0f7511980e2d2bae900a93e7ea77f7d06f0',
    'b6a520fe1c004fc4d0182029003dff4c8a8c5d647006417ba409bbf60633038a',
    'b92369976f3ab0475a94ccebedb58f0d721511ffa01c3bc000cae6fb9201f5e8',
    'ba1548def92f1382ea197f63d29cb62c473dee26828109a63a3be0137d4bd853',
    'baa0d4c0b03401d35740f0d36663aa8c497c0ae8fa00fa7bb9e8d6d7b5ffdc95',
    'bbf19fb4eb027d99c085999c46b6d58f2cfbd0f1124f459b2d52ef0e5844f57b',
    'bc1b98d884d98ccc62442565a9605bc479a11073fca0065efec56a97cdd665e2',
    'bc1cc8c27e8d4dff62f4e8d33bc0dab1d03159480e2e7c85ce6b73ef29b54945',
    'bd4d8200095489e696bb9d50b13ddccdffa700961b635c6d47273f4fbe5c4332',
    'bdd2efba79df0caab096cef6e000df82496ffc38a57e23b5a4ac6667b468446b',
    'be3bd246c521e5f895fdc1241c9a01704b588af80c63b0704f9cb2260c7a0492',
    'bf6b77ac4e52128a6f610ed30c688a08393157bc627e77b02bb4ee3c6d85e99d',
    'bff63972633c0d1af6da164ca55ed28623ac56ff974addc7190038f8962ecf54',
    'c04d5ad8de6afdc4efa9e8144afbc4d5b585213382dcfbd254396ff8f6c325c9',
    'c1a4e63ca7a35cd9586eb045a0dfb98ac7a2faad8aa1ca440208317ef2d635d8',
    'c2b856c4eff093859cafcf4331d2fd73b51178bf5d6a99ec3d0d1f2a3054f481',
    'c3009d85691c71cc576e32890ff30a523cf81ca0932d21a96b216b7a65902c67',
    'c32f74cd28fea0800700a5868041d8cebebaa3c4f5ec28f3bea70f2db175f3c5',
    'c3a1096bbd7143a29ce8aaa1dcc389fe576482cb4177a7bdd27fb4e23170167f',
    'c3efc903e07f2b3d3b8604091aa134d08b7f82a6ae107bf767aceba4e0eb08fe',
    'c413cc849e33d231ef0efc44425069a257b6e30ee32c9783d927fd0c840a0f3a',
    'c60a9fceed2948422f143fa79fd55a43913fa8053ecfff6795cae95d00be3cf9',
    'c673a7150adf19f67c71ddd7f55be24d3274aa61117ef116be808d0166603861',
    'c6d25673fd4183c5d08f3a62711d74e9f0a37ce7bb92ed44336bf07b68ae55d2',
    'c9d6cce8c3253c65597bf19bc84285ea9525180e92c1c114986adee5f5ef1922',
    'ca9cd706c5fc43049b7ef5205c51cb3c03069cbdd60e2b1b17ec6a7bafd422a3',
    'caa4cf51d7afa1760cf7a1028a6cd2dbbdfd2c35227d8278f3d7d3bd6b282480',
    'caadd0404ad54812f9098c728d90185f4064f228698a580e2252d78ee26dcecf',
    'cd2a348f14395fdebbf4ee4f7ea0c841bdf298f3df46cd930f8366b064e0e5db',
    'cd4ed7c15aa3248f9be84cd4ea21128141694351b13ad25db761f10bdd2ea92a',
    'cea3093c5cecf99d6e98c32f311e956bc27f1ed253f8e2fae40481be12e779a4',
    'cf5216afd5f5ff70efdea0dc723a2b888daec59d9d442f3d3e6c1d214fbcba99',
    'd04f7c2d3c3b9286c96e70d583a115be38caae7c6186275305ebc71f178115a3',
    'd0f221ccd668bfb35c054b261f758a81585308c85b597e5e31db238d013396c5',
    'd1c94155a20971bcdb54d54ca150bcfe89848a2bf64cd3fc4311f32247ce6a97',
    'd5208f25eb4cc0b7ec432770ad40edf8bff742d75462c473e8241273e075695f',
    'd55f66d7a354b6fceba807be5dca1c5b1ed124aaf41390e647cad554d0796334',
    'd6b773358a8134d675ddffa62ea806a5b0c4b699d9fe1867f4c4e210d3eae0ee',
    'd6c9bd055e4ba9b16b4621daf345ec61abb00d076d1ddcab6581e2bb19fdf8e3',
    'd757dee0c166850c851b6830acdc6c2f099dcd8982b19df5be1850240bac88e9',
    'd889a565305fdc7591c4f9a3dbb761c42cee5715401645fc967bb731f66ead97',
    'd8901a4884bb6ff04a5b00822f5b3d2fce43be6840e85197b61ac8245dcbf2d7',
    'd9f2cf74df375b550fb2219ab60d48ef9863b54d014d6a7a5e5e7ffbcb1f6121',
    'db611319b7dfd18cd1ec21b5b4679b780217d4eaabfb38762a3c1aa8bbeac730',
    'dc8082f710ed28757e839ddd683859adc788c0eab29678442f95ecffa8a8d549',
    'dc976c47682c68a04f6d5936a34c4f439e83027271ec1496f7e9db7a1b6946de',
    'dcd760a38d8cd8fb02a15df3820cec35129a3fb4758e5d440d8903c1f15f0d0d',
    'ddaef6a261e6c57e22948be453fc9e310b464f2f0a3129b94811dfce32e8201d',
    'def44e34289a0314c0b6e35d24287dc54f7cac782e2b499d6089e10aa4c91ff4',
    'e06c10b999de824b676ffde173fa768dd18b6c65aad265b8006096745756ffb7',
    'e2dbbe4a3111b09f38bb89dee42608f9a64fd404524951fc66a27c4630c5e728',
    'e596de81e6e76982dcc76a5f123fb3ba5059f48cfea3f7a4ded22d2e51921aae',
    'e7d8c1cd408288acdde23c0e5a1659e7251c3c37abb81104fb0ea65487bf8aa7',
    'e7e8890865d00427acd96aa3b65d18c12373a32db57c13782905121882567987',
    'e7ff65f9af3ef0cee32a1967020accf1da10801c802d43d77cba44bc4e986578',
    'e83a19cc036cd271e682b0e53e40a5592ddecb53b3e9427417fdd6abdc938e4b',
    'e98d912028693ee8c30617a345ded83dde358f2a09860ca8d6b8554b9634906c',
    'eab1a93a0f0ce27c8531a061587d81c739d19dc326168b7896f579991759e614',
    'eb2b8cf575ef7bd7343e48d16ae8d0b2f2fb7f58b975466c3ffd199dcb2a84ae',
    'ec21422b9799f8524d0721de196821931cea07135d678f37d60d22e2c0d25f81',
    'f05725d83aea67fac182925cdac9b3f0da4cee7f18a895e240e475c005ac2e4d',
    'f09bb5d7bf4cf695422a607a4b60c6108d16b345888a1cce14bc08081e8285b8',
    'f0d54e692bcaea3498d9240e8f58a165f8f1712b75d473861300de199567d9d2',
    'f2a06ffb8b713c6a3317f27070b24c96c668766b4a5b9d524d076a3e633a27e3',
    'f3c7d02bb3d36599493b80a73bc176d53a7b9d1ec45637a8f7f30b5f0a7fa2ba',
    'f53a24a72080402b42a5fd5f53a9ea523956ed321b3a1ee70ffed95194794b74',
    'f7bcf12f3d32324d61b04cee3447454c90f561a074c6e862d31dd76d6749c0f7',
    'f81b2718e5f408e3d36d042ab7c7b3b0048fd8c2e20e2dbe69ed1ebb21c7497b',
    'f99f3415ab900b04c71869e8de830ca183c4540209ff1baa942c94efdb4873d5',
    'fa28719d3914ccbd700cb80c3bd39ab54fd40da3997a89c8db50054fb90e46cd',
    'faac3d3cbc3f0e2a7d7198fe8017cc5b3cecb394757f2c763a4552a525d167d9',
    'faf509778c4cee0baaf57cda8ea0ce7d6f44206427c43afd55318511e124a9a1',
})

IDENTITIES_PATH = 'frontend/src/design-system/source-identities.json'
LEGACY_IDENTITIES_PATH = 'site/frontend/src/design-system/source-identities.json'
TOKEN = re.compile(r'[A-Za-z_$][A-Za-z0-9_$]*(?:[-.][A-Za-z0-9_$]+)*')
SEGMENT = re.compile(
    r'(?:^|[-_.])(?:v|cycles?|iterations?|iter|it|revision|rev|release|build|patch)[_-]?\d+'
    r'|(?:^|[-_.])c\d{2,}', re.IGNORECASE,
)
CAMEL = re.compile(r'(?<=[a-z0-9])(?:V\d+|C\d{2,}|Cycle[_-]?\d+|Iteration[_-]?\d+|Revision[_-]?\d+|Release[_-]?\d+|Build[_-]?\d+|Patch[_-]?\d+)')
DOM_WORK_VALUE = re.compile(
    r'(data-[\w-]*(?:cycle|iteration|version|revision)[\w-]*)\s*=\s*'
    r'(?:[\"\']([vV]?\d+)[\"\']|\{(\d+)\})', re.IGNORECASE,
)
SOURCE_SUFFIXES = {'.py', '.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx', '.css', '.scss', '.html', '.json', '.yml', '.yaml', '.sh'}
QUOTED_HASH = re.compile(r'([\"\'])[a-f0-9]{40}(?:[a-f0-9]{24})?\1', re.IGNORECASE)
COLOR_VALUE = re.compile(r'(?<=:)\s*#(?:[a-f0-9]{8}|[a-f0-9]{6}|[a-f0-9]{4}|[a-f0-9]{3})(?![\w-])', re.IGNORECASE)
SVG_PATH = re.compile(r'([\"\'])[Mm][-+0-9.,\sMmLlHhVvCcSsQqTtAaZzEe]*\1')
BINARY_IMAGE = re.compile(r'data:image/(webp|png|jpeg|gif|avif);base64,([A-Za-z0-9+/]+={0,2})')
CSS_DECLARATION = re.compile(r'(?<=[;{])(\s*[-\w]+\s*:)([^{};]*)(?=;|\})')
HEX_COLOR = re.compile(r'#(?:[a-f0-9]{8}|[a-f0-9]{6}|[a-f0-9]{4}|[a-f0-9]{3})(?![\w-])', re.IGNORECASE)


def binary_image(match):
    raw = base64.b64decode(match[2], validate=True)
    valid = {'webp': raw.startswith(b'RIFF') and raw[8:12] == b'WEBP',
             'png': raw.startswith(b'\x89PNG\r\n\x1a\n'),
             'jpeg': raw.startswith(b'\xff\xd8'),
             'gif': raw.startswith((b'GIF87a', b'GIF89a')),
             'avif': raw[4:8] == b'ftyp' and b'avif' in raw[8:32]}
    if not valid[match[1]]:
        raise ValueError('invalid opaque image payload')
    return 'binary-image-data'


def git(*args):
    return subprocess.check_output(['git', *args])


def resolve(ref):
    # Resolve before constructing any object specifications. No shell evaluation.
    return git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}').decode().strip()


def tree(ref):
    result = {}
    for record in git('ls-tree', '-r', '-z', ref).split(b'\0'):
        if record:
            metadata, path = record.split(b'\t', 1)
            mode, kind, sha = metadata.decode().split()
            result[path.decode('utf-8')] = (mode, kind, sha)
    return result


def blob(entry):
    if entry[1] != 'blob':
        raise ValueError('unreviewed submodule cannot bypass identifier inspection')
    return git('cat-file', 'blob', entry[2])


def policy_path(entries):
    paths = [path for path in (LEGACY_POLICY_PATH, POLICY_PATH) if path in entries]
    if len(paths) != 1 or entries[paths[0]][:2] != ('100644', 'blob'):
        raise ValueError('exactly one regular policy manifest required')
    return paths[0]


def read_policy(ref):
    entries = tree(ref)
    raw = blob(entries[policy_path(entries)])
    policy = json.loads(raw)
    if policy.get('schema') != 1 or set(policy) != {'schema', 'exceptions'}:
        raise ValueError('invalid exception policy')
    contract_records = set()
    for item in policy['exceptions']:
        fields = {'path', 'literal', 'kind', 'reason'}
        if item.get('kind') == 'verified-contract':
            fields.add('max_count')
        if set(item) != fields:
            raise ValueError('exception must specify exact path, literal, kind and reason')
        if not item['reason'].strip() or not item['literal'] or any(x in item['path'] for x in ('*', '?', '..')):
            raise ValueError('blanket/undocumented exceptions are forbidden')
        if item['kind'] == 'external-action':
            if not re.fullmatch(r'[\w-]+/[\w./-]+@v\d+(?:\.\d+)*', item['literal']):
                raise ValueError('invalid external action version exception')
        elif item['kind'] == 'protocol':
            if not re.fullmatch(r'/(?:[\w-]+/)*v\d+/?|https://[^\s]+', item['literal']):
                raise ValueError('protocol exception must be an exact external address or API path')
        elif item['kind'] == 'external-identifier':
            if not TOKEN.fullmatch(item['literal']) or not (SEGMENT.search(item['literal']) or CAMEL.search(item['literal'])):
                raise ValueError('invalid external identifier exception')
        elif item['kind'] == 'signed-prefix':
            if not re.fullmatch(r'[a-z][a-z0-9-]*-v[0-9]+/', item['literal']):
                raise ValueError('invalid signed prefix exception')
        elif item['kind'] == 'external-label':
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9 .-]* v[0-9]+(?:\.[0-9]+)*', item['literal']):
                raise ValueError('invalid external product version label')
        elif item['kind'] == 'dependency-comment':
            if Path(item['path']).name != 'requirements.txt' or not re.fullmatch(r'#[^\r\n]+', item['literal']):
                raise ValueError('invalid exact requirements comment exception')
        elif item['kind'] == 'verified-contract':
            field, sep, token = item['literal'].partition(':')
            pathname = Path(item['path'])
            key = (item['path'], item['literal'])
            if (not sep or type(item['max_count']) is not int or not 1 <= item['max_count'] <= 16
                    or key in contract_records or pathname.is_absolute()
                    or not (SEGMENT.search(token) or CAMEL.search(token))
                    or not ((field == 'path' and token == pathname.name and item['max_count'] == 1)
                            or (field == 'identifier' and TOKEN.fullmatch(token)))):
                raise ValueError('invalid bounded contract identity exception')
            contract_records.add(key)
        elif item['kind'] != 'historical-source':
            raise ValueError('unknown exception kind')
    return policy


# Exempt recognized metadata values, never entire files, source names or scripts.
WORKFLOW_FILE = re.compile(r'^\.github/workflows/[^/]+\.ya?ml$')
OFFICIAL_ACTION_USE = re.compile(
    r'(?m)^([ \t]*(?:-[ \t]*)?uses:[ \t]*)'
    r'(actions/(?:checkout|setup-node)@v\d+(?:\.\d+)*)'
    r'([ \t]*(?:#.*)?)$'
)
BRANCH_NAME = r'cycle\d{4}/iteration\d{2}-[a-z0-9][a-z0-9._-]*'
BRANCH_ITEM = re.compile(r'^([ \t]*-[ \t]+)(' + BRANCH_NAME + r')([ \t]*(?:#.*)?)$')
BRANCH_REF = re.compile(r'\brefs/heads/' + BRANCH_NAME + r'\b')
GIT_COMMIT_MESSAGE = re.compile(
    r'''(?m)^([ \t]*git[ \t]+commit[ \t]+-m[ \t]+)(['"])(.*?)\2([ \t]*)$'''
)
LOCK_INTEGRITY = re.compile(
    r'("integrity"\s*:\s*")sha(256|384|512)-([A-Za-z0-9+/]+={0,2})(")'
)


def mask_external_metadata(path, text):
    if WORKFLOW_FILE.fullmatch(path):
        text = OFFICIAL_ACTION_USE.sub(
            lambda match: match[1] + 'official-action-reference' + match[3], text
        )
        text = BRANCH_REF.sub('git-branch-reference', text)
        text = GIT_COMMIT_MESSAGE.sub(
            lambda match: match[1] + match[2] + 'commit-message' + match[2] + match[4],
            text,
        )
        # Only items directly nested under a workflow branches: filter.
        branch_indent = None
        lines = []
        for line in text.splitlines(keepends=True):
            stripped = line.rstrip('\r\n')
            spaces = len(stripped) - len(stripped.lstrip(' '))
            branch_key = re.fullmatch(r'[ \t]*branches:[ \t]*(?:#.*)?', stripped)
            if branch_key:
                branch_indent = spaces
            elif stripped.strip() and branch_indent is not None:
                if spaces <= branch_indent:
                    branch_indent = None
                else:
                    line = BRANCH_ITEM.sub(
                        lambda match: match[1] + 'git-branch-reference' + match[3],
                        stripped,
                    ) + line[len(stripped):]
            lines.append(line)
        text = ''.join(lines)
    elif path in ('frontend/package-lock.json', 'site/frontend/package-lock.json'):
        lock = json.loads(text)
        if (not isinstance(lock, dict)
                or not isinstance(lock.get('lockfileVersion'), int)
                or not isinstance(lock.get('packages'), dict)):
            raise ValueError('invalid npm package-lock metadata')
        def mask_integrity(match):
            digest = base64.b64decode(match[3], validate=True)
            if len(digest) != {'256': 32, '384': 48, '512': 64}[match[2]]:
                raise ValueError('invalid npm integrity digest')
            return match[1] + 'npm-integrity-digest' + match[4]
        text = LOCK_INTEGRITY.sub(mask_integrity, text)
    return text

def mask_exact_exception(text, item):
    literal = item['literal']
    quoted = re.escape(literal)
    kind = item['kind']
    if kind == 'external-identifier':
        return TOKEN.sub(lambda match: ' ' * len(literal) if match[0] == literal else match[0], text)
    if kind == 'signed-prefix':
        return re.sub(r"""(?<![\w'"])b(["'])""" + quoted + r'\1', ' ', text)
    if kind == 'dependency-comment':
        return re.sub(r'(?m)^' + quoted + r'(?=\r?$)', ' ', text)
    if kind in {'external-label', 'protocol'}:
        left = r'(?<![\w$.-])' if not literal.startswith('/') else ''
        right = r'(?![\w$-]|\.[\w])'
        return re.sub(left + quoted + right, ' ', text)
    return text.replace(literal, ' ')


def identities(path, content, policy):
    found = Counter()
    for part in path.split('/'):
        if SEGMENT.search(part) or CAMEL.search(part):
            found['path:' + part] += 1
    try:
        text = content.decode('utf-8')
    except UnicodeDecodeError:
        if Path(path).suffix.lower() in SOURCE_SUFFIXES:
            raise ValueError('non-UTF-8 working source cannot be inspected')
        return found
    if '\0' in text:
        if Path(path).suffix.lower() in SOURCE_SUFFIXES:
            raise ValueError('NUL in working source cannot bypass inspection')
        return found
    # This metadata file is validated from the trusted ref, not excluded by glob.
    # Candidate edits to policy are rejected separately, including new exemptions.
    if path in (LEGACY_POLICY_PATH, POLICY_PATH):
        return found
    for item in policy['exceptions']:
        if path == item['path'] and item['kind'] != 'verified-contract':
            text = mask_exact_exception(text, item)
    # Full quoted Git/SHA checksums and CSS declaration values are data, not
    # work-number identities. Selectors/function names are still inspected.
    text = QUOTED_HASH.sub('"checksum"', text)
    text = COLOR_VALUE.sub(' color', text)
    text = SVG_PATH.sub('"svg-path"', text)
    text = BINARY_IMAGE.sub(binary_image, text)
    text = CSS_DECLARATION.sub(lambda match: match[1] + HEX_COLOR.sub('color', match[2]), text)
    text = mask_external_metadata(path, text)
    for match in TOKEN.finditer(text):
        token = match.group()
        if SEGMENT.search(token) or CAMEL.search(token):
            found['identifier:' + token] += 1
    for match in DOM_WORK_VALUE.finditer(text):
        found['attribute:' + match[1] + '=' + (match[2] or match[3])] += 1
    for item in policy['exceptions']:
        if item['kind'] == 'verified-contract' and item['path'] == path:
            key = item['literal']
            if found[key]:
                found[key] -= min(found[key], item['max_count'])
                if not found[key]:
                    del found[key]
    return found


def provenance_path(entries):
    paths = [path for path in (LEGACY_IDENTITIES_PATH, IDENTITIES_PATH) if path in entries]
    if len(paths) > 1 or (paths and entries[paths[0]][:2] != ('100644', 'blob')):
        raise ValueError('ambiguous or invalid historical identity mapping')
    return paths[0] if paths else None


def source_aliases(new, base):
    """Validate inert provenance, never an exemption for live identifiers.

    Only aliases physically present in an ancestor may be recorded; destinations
    must be stable and unique. An approved rename may transfer remaining debt,
    but a copy or new prefix still fails. The frozen sources stay unchanged.
    """
    path = provenance_path(new)
    if path is None:
        return {}
    document = json.loads(blob(new[path]))
    if set(document) != {'source_commit', 'aliases'}:
        raise ValueError('invalid historical identity mapping')
    source = document['source_commit']
    if not re.fullmatch(r'[0-9a-f]{40}', source):
        raise ValueError('identity source must be a pinned ancestor commit')
    git('merge-base', '--is-ancestor', source, base)
    originals = tree(source)
    content = b'\n'.join(blob(entry) for entry in originals.values() if entry[1] == 'blob')
    aliases = document['aliases']
    if not isinstance(aliases, dict) or len(set(aliases.values())) != len(aliases):
        raise ValueError('identity collisions are forbidden')
    for previous, stable in aliases.items():
        if not previous or previous.encode() not in content and previous not in originals:
            raise ValueError('historical alias is absent from its pinned source')
        if not stable or identities(stable, stable.encode(), {'exceptions': []}):
            raise ValueError('destination is not a stable functional identity')
        if any(x in stable for x in ('..', '\n', '\0')):
            raise ValueError('invalid identity destination')
    return aliases


def exact_policy_installation(old, new, trusted):
    if old != trusted:
        return False
    old_path, new_path = policy_path(old), policy_path(new)
    before, after = old[old_path], new[new_path]
    changed_paths = {path for path in old.keys() | new.keys() if old.get(path) != new.get(path)}
    if old_path != new_path:
        return (old_path == LEGACY_POLICY_PATH and new_path == POLICY_PATH
                and changed_paths == {old_path, new_path} and before == after
                and hashlib.sha256(blob(before)).hexdigest() == APPROVED_POLICY_RELOCATION_DIGEST)
    if changed_paths != {old_path}:
        return False
    expected = APPROVED_POLICY_TRANSITIONS.get(hashlib.sha256(blob(before)).hexdigest())
    return expected == hashlib.sha256(blob(after)).hexdigest()


def move_pin(source, target, entry):
    return hashlib.sha256('\0'.join((source, target, *entry)).encode('utf-8')).hexdigest()


def approved_exact_moves(old, new):
    removed = {}
    for source, entry in old.items():
        if source not in new and entry[1] == 'blob':
            removed.setdefault(entry, []).append(source)
    result = {}
    used = set()
    for target, entry in new.items():
        if target in old or entry[1] != 'blob':
            continue
        matches = [source for source in removed.get(entry, ())
                   if move_pin(source, target, entry) in APPROVED_MOVE_PINS]
        if len(matches) > 1 or (matches and matches[0] in used):
            raise ValueError('ambiguous approved move')
        if matches:
            result[target] = matches[0]
            used.add(matches[0])
    return result


def inspect(base, head, policy_ref):
    old, new = tree(base), tree(head)
    trusted = tree(policy_ref)
    trusted_path, candidate_path = policy_path(trusted), policy_path(new)
    policy = read_policy(policy_ref)
    aliases = source_aliases(new, base)
    exact_moves = approved_exact_moves(old, new)
    prior_aliases = {}
    old_map, new_map = provenance_path(old), provenance_path(new)
    if old_map and new_map and (old_map != new_map or old[old_map] != new[new_map]):
        old_source = json.loads(blob(old[old_map]))['source_commit']
        new_source = json.loads(blob(new[new_map]))['source_commit']
        if old_source == new_source:
            prior_aliases = source_aliases(old, base)
    used_previous_paths = set()
    failures = []
    checked = 0
    # Only the already-trusted checker may authorize a standalone, exact policy
    # installation. The candidate cannot approve mixed code or policy changes.
    if candidate_path != trusted_path or new[candidate_path] != trusted[trusted_path]:
        if exact_policy_installation(old, new, trusted):
            policy = read_policy(head)
        else:
            failures.append({'path': POLICY_PATH, 'identity': 'exception policy changed; requires separate OWNER-controlled installation', 'added': 1})
    for path, entry in new.items():
        if old.get(path) == entry:
            continue
        checked += 1
        if path == new_map:
            continue  # validated source provenance, never imported by runtime
        if path in exact_moves:
            # Compare unmasked identities so a path-bound policy is not copied
            # to the destination. New pathname identities are still forbidden.
            no_exceptions = {'exceptions': []}
            current = identities(path, blob(entry), no_exceptions)
            source = exact_moves[path]
            previous = identities(source, blob(old[source]), no_exceptions)
            for identity, count in (current - previous).items():
                failures.append({'path': path, 'identity': identity, 'added': count})
            continue
        current = identities(path, blob(entry), policy)
        previous_path = path if path in old else next((prior for prior, stable in aliases.items()
                                                     if stable == path and prior in old and prior not in new), None)
        if previous_path is None:
            # A repeated historical relocation can carry only the identical blob
            # from its validated, now-removed prior destination. No new debt.
            previous_path = next((prior_aliases[prior] for prior, stable in aliases.items()
                                  if stable == path and prior in prior_aliases
                                  and prior_aliases[prior] in old and prior_aliases[prior] not in new
                                  and old[prior_aliases[prior]] == entry), None)
        if previous_path and previous_path != path:
            if previous_path in used_previous_paths:
                raise ValueError('historical source reused for multiple destinations')
            used_previous_paths.add(previous_path)
        previous = identities(previous_path, blob(old[previous_path]), policy) if previous_path else Counter()
        # The old filename is not carried into the new path. Contents retain the
        # old allowance until each dependency has actually been cleaned up.
        if previous_path and previous_path != path:
            current = Counter({key: count for key, count in current.items() if not key.startswith('path:')})
        for identity, count in (current - previous).items():
            failures.append({'path': path, 'identity': identity, 'added': count})
    return {'guard': 'NO_WORK_PREFIXES', 'base': base, 'head': head,
            'checked_files': checked, 'status': 'FAIL' if failures else 'PASS', 'violations': failures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True)
    parser.add_argument('--head', default='HEAD')
    parser.add_argument('--policy-ref', help='trusted ref; defaults to base')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    try:
        base, head = resolve(args.base), resolve(args.head)
        result = inspect(base, head, resolve(args.policy_ref or args.base))
    except (ValueError, KeyError, UnicodeError, subprocess.CalledProcessError) as error:
        print('NO_WORK_PREFIXES FAIL: inspection could not complete (' + type(error).__name__ + ')', file=sys.stderr)
        return 2
    encoded = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.report:
        args.report.write_text(encoded)
    print(encoded, end='')
    return 1 if result['violations'] else 0


if __name__ == '__main__':
    sys.exit(main())
