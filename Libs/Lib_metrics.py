#! /usr/bin/python
# -*- coding: utf-8 -*-

#############################################################################
# Copyright (©) CEREMA/DTerOCC/DT/OSECC  All rights reserved.               #
#############################################################################

#############################################################################
#                                                                           #
# FONCTIONS DE EVOLUEES SUR LES CALCULS D'INDICATEURS DE QUALITÉES          #
#                                                                           #
#############################################################################


from __future__ import print_function
import sys,os,glob, math, random

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import torch
import numpy as np

from Lib_operator import *
from Lib_log import timeLine
from Lib_display import bold,black,red,green,yellow,blue,magenta,cyan,endC

# debug = 0 : affichage minimum de commentaires lors de l'execution du script
# debug = 3 : affichage maximum de commentaires lors de l'execution du script. Intermédiaire : affichage intermédiaire
debug = 2

# =============================================================================
# FONCTIONS UTILITAIRES D'ÉVALUATION
# =============================================================================
#
# Rôle : Fonctions de calcul de métriques et de génération
#        des sorties visuelles pour l'étape evaluation.
#
# Métriques :
#        computePixels()   → compte TP/FP/FN/TN sur un batch
#                            pixels no-data (-1) ignorés
#        computeMetrics()  → calcule F1, IoU, Précision, Rappel, OA
#        computeRocAuc()   → calcule courbe ROC et AUC sans sklearn
#                            sous-échantillonnage à 2M pixels
#
# Visualisations :
#        saveRocCurve()         → courbe ROC en PNG
#        saveHeatmap()          → carte de chaleur des erreurs en PNG
#        tensorToRgb()          → tensor PyTorch → tableau RGB uint8
#        maskToOverlay()        → superpose un masque sur une image RGB
#        createHeatmapPaire()   → carte TP/FP/FN colorée par tuile
#                                 Vert=TP Rouge=FP Bleu=FN Noir=TN
#        createFigureMatplotlib() → figure 5 colonnes
#                                   T1|T2|GT|Pred|Carte erreurs
#        generateVisualisations() → génère les N visualisations
#                                   catégorisées (bonnes détections,
#                                   faux positifs, faux négatifs,
#                                   sans changement)
#        generateWorstCases()   → génère les N pires tuiles (GT>1%)
# =============================================================================

###########################################################################
# FONCTION computePixels()                                                #
###########################################################################
def computePixels(preds, labels, threshold=0.5):
    """
    # Rôle :
    #     Compte TP, FP, FN, TN sur un batch.
    #     Les pixels no-data (-1) sont ignorés.
    #
    # Paramètres en entrée :
    #     preds     (torch.Tensor) : logits [B, 1, H, W]
    #     labels    (torch.Tensor) : masques [B, 1, H, W]
    #     threshold (float)        : seuil binarisation
    #
    # Paramètres en sortie :
    #     tuple : (TP, FP, FN, TN)
    """
    valid = (labels != -1.0)

    if valid.sum() == 0:
        return 0.0, 0.0, 0.0, 0.0

    preds  = preds[valid]
    labels = labels[valid]

    preds  = (torch.sigmoid(preds) > threshold).float()
    labels = labels.float()
    TP = (preds * labels).sum().item()
    FP = (preds * (1 - labels)).sum().item()
    FN = ((1 - preds) * labels).sum().item()
    TN = ((1 - preds) * (1 - labels)).sum().item()
    return TP, FP, FN, TN

###########################################################################
# FONCTION computeMetrics()                                               #
###########################################################################
def computeMetrics(TP, FP, FN, TN=0):
    """
    # Rôle :
    #     Calcule F1, IoU, Précision, Rappel, OA.
    #
    # Paramètres en entrée :
    #     TP, FP, FN, TN (float) : compteurs de pixels
    #
    # Paramètres en sortie :
    #     dict : f1, iou, precision, recall, oa
    """
    f1        = 2 * TP / (2 * TP + FP + FN + 1e-8)
    iou       = TP / (TP + FP + FN + 1e-8)
    precision = TP / (TP + FP + 1e-8)
    recall    = TP / (TP + FN + 1e-8)
    oa        = (TP + TN) / (TP + FP + FN + TN + 1e-8)
    return {'f1' : f1, 'iou' : iou, 'precision': precision, 'recall' : recall, 'oa' : oa}

###########################################################################
# FONCTION computeRocAuc()                                                #
###########################################################################
def computeRocAuc(all_probs, all_labels):
    """
    # Rôle :
    #     Calcule la courbe ROC et l'AUC sans sklearn.
    #     Sous-échantillonnage à 2M pixels pour performance.
    #
    # Paramètres en entrée :
    #     all_probs  (np.array) : probabilités prédites
    #     all_labels (np.array) : labels binaires réels
    #
    # Paramètres en sortie :
    #     tuple : (fpr, tpr, auc)
    """
    if len(all_probs) > 2_000_000:
        idx = np.random.choice(len(all_probs), 2_000_000, replace=False)
        all_probs  = all_probs[idx]
        all_labels = all_labels[idx]

    thresholds = np.linspace(0, 1, 201)
    P          = all_labels.sum()
    N          = len(all_labels) - P
    fpr_list   = []
    tpr_list   = []

    for t in thresholds:
        pred = (all_probs >= t).astype(np.float32)
        tp   = (pred * all_labels).sum()
        fp   = (pred * (1 - all_labels)).sum()
        tpr_list.append(tp / (P + 1e-8))
        fpr_list.append(fp / (N + 1e-8))

    fpr   = np.array(fpr_list)
    tpr   = np.array(tpr_list)
    ordre = np.argsort(fpr)
    auc   = float(np.trapz(tpr[ordre], fpr[ordre]))
    return fpr, tpr, auc

###########################################################################
# FONCTION saveRocCurve()                                                 #
###########################################################################
def saveRocCurve(fpr, tpr, auc, output_path, titre):
    """
    # Rôle :
    #     Sauvegarde la courbe ROC en PNG.
    #
    # Paramètres en entrée :
    #     fpr         (np.array) : taux faux positifs
    #     tpr         (np.array) : taux vrais positifs
    #     auc         (float)    : aire sous la courbe
    #     output_path (str)      : chemin PNG de sortie
    #     titre       (str)      : titre du graphique
    #
    # Paramètres en sortie :
    #     Aucun  sauvegarde le PNG
    """
    fig, ax = plt.subplots(figsize=(6, 5))
    ax.plot(fpr, tpr, color='steelblue', lw=2, label=f'ROC (AUC = {auc:.4f})')
    ax.plot([0, 1], [0, 1], 'k--', lw=1, alpha=0.5)
    ax.set_xlabel('Taux de faux positifs')
    ax.set_ylabel('Taux de vrais positifs')
    ax.set_title(f'Courbe ROC  {titre}')
    ax.legend(loc='lower right')
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    print(cyan + "saveRocCurve() : " + endC + f"ROC → {output_path}")
    return

###########################################################################
# FONCTION saveHeatmap()                                                  #
###########################################################################
def saveHeatmap(error_map, count_map, output_path, titre):
    """
    # Rôle :
    #     Sauvegarde la carte de chaleur des erreurs en PNG.
    #
    # Paramètres en entrée :
    #     error_map   (np.array) : somme erreurs par pixel
    #     count_map   (np.array) : nombre tuiles par pixel
    #     output_path (str)      : chemin PNG de sortie
    #     titre       (str)      : titre du graphique
    #
    # Paramètres en sortie :
    #     Aucun  sauvegarde le PNG
    """
    rate_map = np.where(count_map > 0, error_map / count_map, 0.0)
    fig, ax = plt.subplots(figsize=(6, 6))
    im = ax.imshow(rate_map, cmap='hot', vmin=0, vmax=1)
    plt.colorbar(im, ax=ax, label="Taux d'erreur")
    ax.set_title(f"Carte de chaleur des erreurs  {titre}")
    ax.axis('off')
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    print(cyan + "saveHeatmap() : " + endC + f"Heatmap → {output_path}")
    return

###########################################################################
# FONCTION tensorToRgb()                                                  #
###########################################################################
def tensorToRgb(tensor):
    """
    # Rôle :
    #     Convertit un tensor image en tableau RGB uint8.
    #
    # Paramètres en entrée :
    #     tensor (torch.Tensor) : image [C, H, W]
    #
    # Paramètres en sortie :
    #     np.array : image RGB [H, W, 3] uint8
    """
    arr = tensor.cpu().numpy()
    if arr.shape[0] >= 3:
        arr = arr[:3]
    elif arr.shape[0] == 1:
        arr = np.repeat(arr, 3, axis=0)
    arr = arr.transpose(1, 2, 0)
    arr = (arr * 255).clip(0, 255).astype(np.uint8)
    return arr

###########################################################################
# FONCTION maskToOverlay()                                                #
###########################################################################
def maskToOverlay(image_rgb, mask_array, color=(255, 0, 0)):
    """
    # Rôle :
    #     Superpose un masque binaire sur une image RGB.
    #
    # Paramètres en entrée :
    #     image_rgb  (np.array) : image RGB [H, W, 3]
    #     mask_array (np.array) : masque binaire [H, W]
    #     color      (tuple)    : couleur overlay RGB
    #
    # Paramètres en sortie :
    #     np.array : image avec overlay [H, W, 3]
    """
    overlay            = image_rgb.copy()
    pixels             = mask_array > 0.5
    overlay[pixels, 0] = color[0]
    overlay[pixels, 1] = color[1]
    overlay[pixels, 2] = color[2]
    return overlay

###########################################################################
# FONCTION createHeatmapPaire()                                           #
###########################################################################
def createHeatmapPaire(mask_reel, mask_pred):
    """
    # Rôle :
    #     Crée une carte d'erreur TP/FP/FN colorée.
    #     Vert  (0,200,0)  : TP changement bien détecté
    #     Rouge (255,0,0)  : FP fausse alarme
    #     Bleu  (0,0,255)  : FN changement manqué
    #     Noir             : TN inchangé correct
    #
    # Paramètres en entrée :
    #     mask_reel (np.array) : masque réel [H, W]
    #     mask_pred (np.array) : masque prédit [H, W]
    #
    # Paramètres en sortie :
    #     np.array : carte erreurs RGB [H, W, 3]
    """
    H, W    = mask_reel.shape
    heatmap = np.zeros((H, W, 3), dtype=np.uint8)
    TP = (mask_pred > 0.5) & (mask_reel > 0.5)
    FP = (mask_pred > 0.5) & (mask_reel < 0.5)
    FN = (mask_pred < 0.5) & (mask_reel > 0.5)
    heatmap[TP] = [0,   200, 0  ]
    heatmap[FP] = [255, 0,   0  ]
    heatmap[FN] = [0,   0,   255]
    return heatmap

###########################################################################
# FONCTION createFigureMatplotlib()                                       #
###########################################################################
def createFigureMatplotlib(before_rgb, after_rgb, mask_reel, mask_pred, titre, metriques, output_path, year_t1='2018', year_t2='2024'):
    """
    # Rôle :
    #     Génère une figure matplotlib 5 colonnes.
    #     Colonnes : T1 | T2 | GT | Pred | Carte erreurs
    #     Légende  : TP=vert FP=rouge FN=bleu TN=noir
    #
    # Paramètres en entrée :
    #     before_rgb  (np.array) : image T1 RGB [H, W, 3]
    #     after_rgb  (np.array) : image T2 RGB [H, W, 3]
    #     mask_reel  (np.array) : masque GT [H, W]
    #     mask_pred  (np.array) : masque prédit [H, W]
    #     titre      (str)      : titre figure
    #     metriques  (dict)     : f1, iou, precision, recall
    #     output_path (str)     : chemin PNG sortie
    #     year_t1   (str)      : année image T1
    #     year_t2   (str)      : année image T2
    #
    # Paramètres en sortie :
    #     Aucun  sauvegarde la figure
    """
    after_reel  = maskToOverlay(after_rgb, mask_reel)
    after_pred  = maskToOverlay(after_rgb, mask_pred)
    heatmap_par = createHeatmapPaire(mask_reel, mask_pred)

    fig, axes = plt.subplots(1, 5, figsize=(25, 6))
    fig.patch.set_facecolor('#1a1a1a')

    images_list = [
        (before_rgb, f"Image T1 ({year_t1})"),
        (after_rgb, f"Image T2 ({year_t2})"),
        (after_reel, f"Vérité terrain\n" f"({mask_reel.mean()*100:.1f}% changement)"),
        (after_pred, f"Prédiction modèle\n" f"({mask_pred.mean()*100:.1f}% prédit)"),
        (heatmap_par, "Carte d'erreurs"),
    ]

    for ax, (img, label) in zip(axes, images_list):
        ax.imshow(img)
        ax.set_title(label, color='white', fontsize=13, fontweight='bold', pad=8)
        ax.axis('off')
        ax.set_facecolor('#1a1a1a')

    titre_complet = (
        f"{titre}\n"
        f"F1={metriques['f1']:.3f}   "
        f"IoU={metriques['iou']:.3f}   "
        f"Précision={metriques['precision']:.3f}   "
        f"Rappel={metriques['recall']:.3f}"
    )
    fig.suptitle(titre_complet, color='#FFD700', fontsize=13, fontweight='bold', y=1.02)

    legende_list = [
        mpatches.Patch(color=(0, 200/255, 0), label='TP  Changement bien détecté'),
        mpatches.Patch(color=(1, 0, 0), label='FP  Fausse alarme'),
        mpatches.Patch(color=(0, 0, 1), label='FN  Changement manqué'),
        mpatches.Patch(facecolor=(0.1, 0.1, 0.1), edgecolor='white', label='TN  Inchangé correct'),
    ]
    fig.legend(handles        = legende_list,
               loc            = 'lower center',
               ncol           = 4,
               fontsize       = 11,
               facecolor      = '#1a1a1a',
               edgecolor      = 'white',
               labelcolor     = 'white',
               bbox_to_anchor = (0.5, -0.08))

    plt.tight_layout()
    fig.savefig(output_path, dpi = 150, bbox_inches = 'tight', facecolor = '#1a1a1a')
    plt.close(fig)
    return

###########################################################################
# FONCTION generateVisualisations()                                       #
###########################################################################
def generateVisualisations(samples_list, output_dir, titre_dataset):
    """
    # Rôle :
    #     Génère les visualisations 5 colonnes catégorisées.
    #
    # Paramètres en entrée :
    #     samples_list  (list) : liste (categorie, sample)
    #     output_dir    (str)  : dossier de sortie
    #     titre_dataset (str)  : titre pour les figures
    #
    # Paramètres en sortie :
    #     Aucun  sauvegarde les figures
    """
    os.makedirs(output_dir, exist_ok=True)

    for idx, (categorie, sample) in enumerate(samples_list):
        im1_vis, im2_vis, lbl_vis, prd_vis, m_i, nom = sample

        before_rgb = tensorToRgb(im1_vis)
        after_rgb = tensorToRgb(im2_vis)

        titre = (f"{categorie} | " f"{titre_dataset} | {nom}")
        nom_f = f"{idx+1:02d}_{categorie}.png"
        output_path = os.path.join(output_dir, nom_f)

        createFigureMatplotlib(before_rgb, after_rgb, lbl_vis, prd_vis, titre, m_i, output_path)

        if debug >= 2:
            print(cyan + "generateVisualisations() : " + endC + f"  {idx+1}/{len(samples_list)}" f"  {nom_f}")

    print(cyan + "generateVisualisations() : " + endC + f"{len(samples_list)} visu → {output_dir}")
    return

###########################################################################
# FONCTION generateWorstCases()                                           #
###########################################################################
def generateWorstCases(per_item_list, output_dir, n_worst, titre_dataset):
    """
    # Rôle :
    #     Génère les visualisations des N pires tuiles
    #     avec GT > 1% de changement.
    #
    # Paramètres en entrée :
    #     per_item_list (list) : métriques par tuile
    #     output_dir    (str)  : dossier de sortie
    #     n_worst       (int)  : nombre worst cases
    #     titre_dataset (str)  : titre pour les figures
    #
    # Paramètres en sortie :
    #     Aucun  sauvegarde les figures
    """
    os.makedirs(output_dir, exist_ok=True)

    tries_list = sorted([t for t in per_item_list if t['pct_gt'] > 0.01], key=lambda x: x['f1'])[:n_worst]

    print(cyan + "generateWorstCases() : " + endC + f"{len(tries_list)} worst cases (GT > 1%)")

    for rank, t in enumerate(tries_list):
        before_rgb = tensorToRgb(t['im1'])
        after_rgb = tensorToRgb(t['im2'])

        m_i = {'f1' : t['f1'], 'iou' : t['iou'], 'precision': t['precision'], 'recall' : t['recall']}

        titre = (f"Worst case {rank+1}/" f"{len(tries_list)} " f"| {titre_dataset} " f"| id={t['id']}")

        nom_f = (f"{rank+1:02d}_worst" f"_id{t['id']}.png")
        output_path = os.path.join(output_dir, nom_f)

        createFigureMatplotlib(before_rgb, after_rgb, t['lbl'], t['prd'], titre, m_i, output_path)

        print(cyan + "generateWorstCases() : " + endC + f"[{rank+1:02d}] " f"id={t['id']}  " f"F1={t['f1']:.3f}  " f"GT={t['pct_gt']*100:.1f}%  " f"Pred={t['pct_pred']*100:.1f}%")

    print(cyan + "generateWorstCases() : " + endC + f"Worst cases → {output_dir}")
    return
